> **Retrato histórico — não é o estado atual.** Este documento descreve o commit `9d6af3b` (análise de 2026-11-02;
> o commit é de 2026-11-01). Contagens (testes, rotas, funções), itens marcados como ausentes, pendentes ou sem tela
> e as recomendações abaixo valiam naquele momento, e muitos foram implementados depois. Para o estado atual, veja
> `BACKLOG.md` (plano e itens concluídos), `README.md` e os documentos em `docs/` (por exemplo `docs/contracts.md`,
> `docs/sources.md`, `docs/manifests.md`). Não edite os números aqui para "atualizá-los": mantenha-os como registro.

# PersonalBB — análise, pendências e roadmap (2026-11-02)

> **Decisão de 2026-11-02**: o app continua **privado** (não será distribuído ao público). A seção 6 fica como
> referência para o futuro; a implementação desta rodada segue o resto do documento e `docs/auth-v2.md` (contas com
> senha, chaves de ativação e licença por prazo).

Análise feita sobre o commit `9d6af3b` (branch `claude/magical-allen-8h1hfi`). Tudo marcado **verificado** foi rodado
ou lido no código nesta sessão; o resto é recomendação. Preços de terceiros foram consultados em 2026-11-02 e mudam:
confira antes de assinar.

## 0. Resumo executivo

- **O app está saudável**: 1.413 testes Python passam em ~21 s, `tsc` sem erros, 32 testes de UI passam, o build do
  Vite fecha. São ~42 mil linhas de Python (119 módulos, 163 rotas GET + 43 POST) e ~31 mil linhas de TypeScript
  (~104 funções no terminal).
- **A maior pendência é a Etapa 5, que está pela metade**: 9 módulos do worker estão prontos e testados, mas nenhuma
  das rotas deles está registrada (todas devolvem 404 — verificado), e 3 telas prontas não são importadas, então os
  comandos `TESE`, `DECI`, `HYPO` e `IVS` não existem no terminal. `RBT`, `VTGT`, `PAIR`, `FCTR` e a significância do
  `SEAS` não têm tela.
- **Para virar produto público, o bloqueio não é técnico, é licença de dados e marca**: os planos baratos de dados são
  "uso pessoal"; dados B3 exibidos a terceiros exigem licença da B3; e o nome/visual remetem à Bloomberg. O caminho
  viável é **"traga sua própria chave" (BYOK) + dados públicos (CVM/BCB/IBGE/Tesouro) pré-processados por nós**.
- **Robustez**: o núcleo de dados é bom (proveniência, frescor, point-in-time). Os pontos fracos estão na operação:
  não há CI, atualização automática, assinatura do instalador, rotação de log, backup automático nem limite de cache
  aplicado. O worker usa porta fixa e não tem token com a UI.

---

## 1. Tarefas pendentes (o que está aberto hoje)

### 1.1 Etapa 5 — conectar o que já existe (prioridade 1, esforço S–M)
Verificado no commit `9d6af3b`: `curl` nas rotas abaixo devolvia **404**, enquanto `/api/garch` (Etapa 3) devolvia 200.
**Atualização**: rotas e imports foram ligados nesta sessão (commit `628bd37`); as telas que faltam estão sendo
construídas.

| Comando | Worker (pronto + testes) | Rota registrada em `app.py`? | Tela |
|---|---|---|---|
| `TESE` teses | `thesis.py` (`/api/tese`) | **não** | `journal.ts` existe, **não importado** |
| `DECI` diário de decisões | `decisions.py` (`/api/deci`) | **não** | `journal.ts` existe, **não importado** |
| `HYPO` teste de hipótese | `hypo.py` (`/api/hypo`) | **não** | `hypo.ts` existe, **não importado** |
| `IVS` superfície de vol | `volsurface.py` (`/api/ivs/<t>`) | **não** | `volsurface.ts` existe, **não importado** |
| `RBT` backtest por regras | `rulebt.py` (`/api/rbt/<t>`) | **não** | **não existe** |
| `VTGT` vol-targeting | `vtgt.py` (`/api/vtgt`) | **não** | **não existe** |
| `PAIR` pares/cointegração | `pairs.py` | **não** | **não existe** |
| `FCTR` fatores Brasil | `brfactors.py` (`/api/fctr`) | **não** | **não existe** |
| `SEAS` com significância | `seasstats.py` (`/api/seas/sig/<t>`) | **não** | não ligada ao `SEAS` |

Como fazer: registrar os 9 módulos no fim de `sidecar/src/personalbb_worker/app.py` (mesmo padrão das etapas 3 e 4),
importar `journal`, `hypo` e `volsurface` em `apps/desktop/src/functions/index.ts`, escrever as 5 telas que faltam e
documentar as rotas no `APIDOC`. **Prevenção**: um teste que percorre os módulos, encontra todo `ROUTES_GET/POST` e
falha se algum não estiver em `app.ROUTES_*` — hoje o `test_apidoc_coverage` passa porque só olha as rotas registradas.

### 1.2 Pendências declaradas no README e no BACKLOG
- Assinatura de código do instalador (o SmartScreen avisa) e atualização de dados com o app fechado (tarefa agendada).
- P3: ajuda para IRPF/DARF, contexto compartilhado com outros apps, ratings manuais e tags de M&A.
- Itens marcados como **não testados** no BACKLOG: barra de título própria no app instalado; ASK novo visual "not yet
  run against the real model"; `excel/PersonalBB.bas` nunca importado no Excel.
- Plano `docs/plan-modern-quant.md`: o código indica a Etapa 1b concluída (tema moderno claro em `topbar.ts`/`panels.ts`,
  ASK em estilo chat com Histórico/Nova, copiar e regenerar); a Etapa 5 era a pendência real (seção 1.1).
- README e BACKLOG não citam as Etapas 1–5, os temas moderno/moderno claro nem a contagem atual de funções.

### 1.3 Dados gratuitos identificados e ainda não usados
- **CVM IPE "Relatório de Agência de Rating"** (375 arquivos só em 2026, segundo `docs/paid-data-sources.md`): nada no
  código consome. Dá uma lista de relatórios de rating por emissor no `DEB`/`RELS`/`DOCS` e, com o pipeline de IA que
  já existe, a extração da nota.
- **Transcrições de calls no IPE**: não há categoria própria; aparecem só quando a empresa as arquiva por vontade
  própria (em geral em "Comunicado ao Mercado › Apresentações a analistas"). Servem de complemento — para as ADRs, o
  EarningsCall (seção 8) cobre melhor.
- **CADE "atos de concentração"** (a API do catálogo gov.br pode ser restrita a órgãos públicos; alternativa: busca
  pública do CADE/SEI) e fatos relevantes de M&A: base para a tag de M&A pendente da P3.
- **SEC Form 13F data sets** (trimestrais, gratuitos): permitem a lista completa de gestores por ação nos EUA — o
  README e `holders.py` dizem que o 13F completo "não é grátis"; corrigir.

### 1.4 Defeitos e dívidas encontrados nesta revisão
| # | Achado (verificado) | Efeito | Correção |
|---|---|---|---|
| 1 | Testes não isolam `PERSONALBB_MODE`: com `PERSONALBB_MODE=fixtures` no ambiente, **13 testes falham** (aircraft, gmm, vessels, vintages, volsurface…) | CI ou dev com a variável exportada vê falsos negativos | `sidecar/tests/_isolation.py` deve fixar `PERSONALBB_MODE=live` (ou remover a variável) |
| 2 | `RAW_CACHE_MAX_BYTES` (20 GiB) só é exibido em `/api/status`; **nenhum código aplica o limite** | cache bruto cresce sem fim | limpeza LRU por fonte ao passar do limite |
| 3 | Tabela `kv` guarda histórico completo do brapi como JSON em texto (até ~1 MB por ticker), sem expiração | SQLite incha | gravar só em `price_bar`; TTL e `VACUUM` periódico |
| 4 | `net.cached_file`, `kvcache.cached` e `brapi.quote` não têm *single-flight*: dois painéis pedindo o mesmo arquivo baixam em paralelo e escrevem o mesmo `.part` | chamadas duplicadas (quota brapi de 500 mil/mês) e risco de arquivo corrompido | um lock por chave; o segundo pedido espera o primeiro |
| 5 | Log do worker é aberto em modo *append* para sempre (`main.rs`), sem rotação | arquivo cresce indefinidamente | rotação por tamanho (ex.: 5 × 5 MB) |
| 6 | `api.ts`: `fetch` sem timeout; a mensagem de erro manda "iniciar com scripts/dev.ps1 worker" também no app instalado | painel girando para sempre numa fonte lenta; mensagem errada para o usuário final | timeout + botão "tentar de novo" + mensagem conforme o modo (instalado = estado do supervisor) |
| 7 | Upload aceita até 600 MB, lidos inteiros para a memória (`app.py::_body`) | pico de memória | ler em blocos para arquivo temporário |
| 8 | ~30 módulos criam as próprias tabelas; não há versão de schema (`PRAGMA user_version`) nem migrações centralizadas | atualizar o app com dados antigos fica arriscado à medida que há usuários | registro único de migrações numeradas |

---

## 2. Otimizações de desempenho

Medido localmente (modo fixtures): `/api/health` 2,4 ms, `/api/prices` 6,2 ms, `/api/monitor` 5,1 ms; GARCH com
5.000 retornos em 0,10 s e HMM de 4 estados em 0,88 s, em Python puro. Ou seja, **o gargalo real são as fontes
externas e o carregamento da interface, não o worker**.

1. **Dividir o bundle da interface** (maior ganho visível). Hoje é um único `index.js` de **1,6 MB (571 KB gzip)** que
   carrega as ~104 funções, Leaflet, os gráficos e 4 temas no boot. O `registry` pode guardar um *loader*
   (`() => import("./functions/vol")`) e carregar a função no primeiro uso. Expectativa: boot com 60–70% menos JS.
   O CSS (253 KB) pode ir junto, por função.
2. **Single-flight + dedupe de requisições** no worker (item 4 acima) e, na UI, um cache de requisições em voo por URL
   (W, CHART, GD e CGRID pedem o mesmo ticker ao mesmo tempo).
3. **Pool de threads fixo no servidor HTTP**: `ThreadingHTTPServer` cria uma thread por requisição, e cada thread nova
   abre uma conexão SQLite e roda `PRAGMA` + checagem de migração + todo o `SCHEMA`. Um servidor com
   `ThreadPoolExecutor` (8–16 threads) reaproveita as conexões. Também ajuda trocar para HTTP/1.1 com keep-alive.
4. **Roteamento**: 206 regex testadas em sequência a cada requisição; despachar por prefixo (`/api/<grupo>/`) é trivial.
5. **Pré-computar à noite** o que é caro e igual para todos: métricas do `SCREEN` (~440 DFPs), universo PIT, fatores,
   betas. Hoje isso roda no primeiro uso, na máquina do usuário.
6. **Acelerador opcional para quant em corte transversal** (FACT/BTST/RMAP com centenas de ativos × anos): o Python
   puro dá conta por ativo, mas não em escala. Manter o núcleo sem dependências e, se houver `numpy`/DuckDB, usar.
   DuckDB lendo Parquet também resolveria o `QL` sobre dados grandes.

---

## 3. Experiência do usuário

Observado nos prints da interface (Vite + worker em modo fixtures, 1600×900) e no código:

**Corrigir já**
- Barra do `W` quebra linha em meio painel ("Padrão" cai para a 2ª linha) — agrupar ações num menu "⋯".
- A barra de %1D dentro da célula cobre metade dos dígitos (`-2,|02%`), ficando ilegível — barra atrás do texto, com
  opacidade, ou à esquerda do número.
- Coluna "Flag" com `d`/`xd` é críptica — ícone + tooltip com a data-com.
- Coluna "Nome" e "sem preços" em monoespaçada destoam do resto — sans-serif em texto, mono só em números.
- Erros de conexão em português técnico ("Worker indisponível (127.0.0.1:18100)") — trocar por linguagem de usuário.

**Melhorias de fluxo**
- **Primeira execução guiada**: assistente que pede as chaves (brapi, FRED, Anthropic…) mostrando o que cada uma
  libera, testa e carrega um workspace de exemplo. Hoje o usuário novo cai em painéis "sem preços".
- **Fluxos prontos ("receitas")**: "Analisar empresa" abre DESC + FIN + CHART + COMP + DOCS ligados no mesmo grupo;
  "Revisar carteira" abre PORT + PERF + RISK + EXPO; "Macro do dia" abre GMM + CAL + FOCUS + CURVE. Com ~104 mnemônicos,
  a descoberta é o maior atrito.
- **Links "próximo passo"** no rodapé de cada função (FIN → DCF, COMP; OPT → IVS, HIVG; RISK → SCEN).
- **Sincronizar preferências e workspaces na conta**: hoje workspaces, listas do W e preferências vivem no
  `localStorage` do WebView — somem se o perfil do WebView2 for limpo e não acompanham o usuário em outro computador.
  O cofre já cifra chaves na conta; o mesmo mecanismo serve para as preferências.
- **Notificações do sistema** (Tauri notification) para `SALT` e `ALRT`, inclusive com o app minimizado.
- **Acessibilidade**: paleta alternativa para daltonismo (azul/laranja no lugar de verde/vermelho), contraste dos
  textos secundários e foco visível em todos os controles.
- **Estados vazios e erros com ação**: "fonte X fora do ar — mostrando dados de 14:05" + "tentar de novo". O worker já
  devolve `stale`; nem toda tela mostra.

---

## 4. Expansão: mais dados e painéis

### 4.1 Fundamentalista (Brasil, grátis e redistribuível)
| Novo painel / dado | Fonte gratuita | Por que importa |
|---|---|---|
| **Quem são os fundos donos da ação** ("13F brasileiro") | CVM Dados Abertos — fundos, **CDA** em lote (composição da carteira, mensal). Hoje o `FUNDS` lê o CDA de *um* fundo pelo brapi; falta a visão invertida (ação → fundos) | mostra concentração, entradas e saídas por gestora; cobertura que terminais globais têm fraca para o Brasil |
| **Fluxo e desempenho de fundos** | CVM — informe diário de fundos (cota, PL, captação, resgate) | ranking, fluxo por classe, "smart money" |
| **FIIs a fundo** | CVM — informe mensal/trimestral de FII (vacância, inquilinos, imóveis) | hoje o `FII` depende do brapi |
| **Remuneração, partes relacionadas, principais clientes** | CVM — FRE (o `HDS` já lê o FRE para acionistas) | governança e, quando divulgados, clientes relevantes (um "SPLC" parcial) |
| **Informações ASG** | CVM — FRE: só os dados de diversidade (gênero, raça, PcD, idade de administradores e empregados) vêm estruturados; o item 1.9 (relatórios ASG, materialidade, inventário de GEE) só no documento | ESG parcial sem pagar provedor |
| **Ratings e transcrições** | CVM IPE (item 1.3) + IA | fecha lacunas que a doc de dados pagos dizia não ter fonte barata |
| **Base de fundamentos padronizada** | CVM DFP/ITR (desde 2010) mapeados para um plano único (receita, EBITDA, dívida líquida, FCFF) | comparação entre empresas e séries longas para quant |
| **KPIs setoriais extraídos dos releases** | IPE (releases/ITR) + extração por IA, com revisão | bancos (carteira, inadimplência), varejo (SSS), energia, saneamento |
| **Tesouro Direto desde 2004** | Tesouro Transparente (CSV desde dez/2004; 2002–2004 só em planilhas anuais) | histórico de taxas para BOND/CURVE |

### 4.2 Macro e dados alternativos brasileiros (diferencial real)
Comex Stat (API REST oficial: exportações por produto e destino — minério, soja, petróleo), ONS (portal de dados
abertos e bucket S3 público: carga de energia, proxy diário de atividade), ANP (preços de combustíveis, arquivos CSV
semestrais, sem API), Novo CAGED (microdados mensais no FTP do PDET, sem API), Anfavea (veículos), arrecadação federal, IBGE
PIM/PMC/PMS desagregados. Com isso dá para montar um **nowcast do PIB/IBC-Br** (modelo de fatores sobre séries mensais)
e painéis setoriais que nenhum terminal internacional tem para o Brasil.

### 4.3 Quant
- **Fatores brasileiros de referência**: NEFIN-USP (mercado, SMB, HML, WML, IML, livre de risco — ver seção 8) para
  regressões de carteira e atribuição; combinar com os fatores PIT próprios (VALUE/EP já existem).
- **Backtest sério**: walk-forward, validação cruzada com purga, *Deflated Sharpe Ratio*, custos da B3
  (emolumentos + corretagem + *slippage* proporcional ao ADTV), universo sem viés de sobrevivência a partir do COTAHIST
  completo (desde 1986).
- **Opções**: superfície (IVS, pendente), histórico de skew e estrutura a termo, put/call a partir das posições em
  aberto da B3.
- **Juros**: prêmio a termo (ACM do NY Fed para os EUA, grátis; estimativa própria para a curva DI), juro real ex-ante
  (Focus × DI), regra de Taylor.
- **Painéis fundamentalistas com o que já existe**: escores de qualidade (Piotroski F, Altman Z adaptado, Beneish M),
  decomposição DuPont do ROE, *accruals* e conversão de caixa, sustentabilidade do dividendo (payout × FCF), recompras
  (IPE + FRE), muro de vencimentos da dívida por emissor (notas + SND), surpresa de indicadores macro (Focus × real).
- **Painéis novos sugeridos**: Painel Empresa (tear sheet em PDF gerado pelo ASK), Painel Setor (KPIs + múltiplos +
  dispersão), Painel Fatores (retornos e exposição), Painel Fluxo (estrangeiro na B3 + fundos CVM + câmbio),
  Painel Dividendos (agenda de data-com, *yield on cost*), Painel Crédito Privado (debêntures × DI com histórico
  acumulado).

---

## 5. Infraestrutura mais robusta

| Área | Hoje | Proposta | Esforço |
|---|---|---|---|
| **CI** | não há `.github/` | GitHub Actions em Windows + Linux: `unittest`, `tsc`, testes TS, `vite build`, `cargo check`; instalador NSIS em *tags* | S |
| **Testes de contrato com fontes** | testes usam *mocks* | job noturno que chama cada fonte real (CVM, BCB, B3, brapi…) e abre uma issue quando um formato muda — órgãos públicos mudam layout sem aviso | M |
| **Testes de UI** | 32 testes de funções puras | Playwright contra o worker em fixtures: abrir cada função e checar que renderiza sem erro (smoke de ~104 telas) | M |
| **Registro de rotas** | imports manuais em cascata em `app.py` | descoberta automática dos módulos com `ROUTES_*` + teste de cobertura (evita outra Etapa 5 "sumida") | S |
| **Atualização** | manual | `tauri-plugin-updater` com manifesto assinado no GitHub Releases; canais estável/beta | M |
| **Assinatura** | instalador sem assinatura | certificado de *code signing* IV/OV (ex.: SSL.com ~US$ 129/ano [P]); o Azure Artifact (Trusted) Signing **não** aceita pessoa física no Brasil (só EUA/Canadá) | S + custo anual |
| **Erros** | só log local | Sentry/GlitchTip opcional (opt-in), com limpeza de dados pessoais, para TS e Python; botão "Exportar diagnóstico" no `STATUS` | S |
| **Observabilidade** | estatísticas por fonte só em memória | latência p50/p95, taxa de erro, último sucesso e quota por fonte persistidos e em gráfico no `SOURCES`; meta de frescor por base (ex.: Focus até segunda 09:00) com alerta | M |
| **Qualidade de dados** | não há validação dos números | checagens noturnas e na ingestão: saltos de preço sem evento corporativo, brapi × COTAHIST no mesmo dia, Ativo = Passivo + PL, caixa da DFC × balanço, ações em circulação × FRE; resultado no `STATUS` | M |
| **Contas (Supabase)** | projeto gratuito (sa-east-1) | o plano gratuito pausa projetos inativos — o login depende dele: tarefa agendada que chama `pbb_status` (mantém ativo), `pg_dump` cifrado do esquema `pbb` e procedimento de restauração; ou Supabase Pro (~US$ 25/mês) | S |
| **Dados do usuário** | ledger, teses, decisões e desenhos só no SQLite local | backup diário automático (API de backup do SQLite) + backup cifrado opcional na conta | S |
| **Cache** | sem limite efetivo | limite LRU, TTL na `kv`, `VACUUM` (itens 2–3 da seção 1.4) | S |
| **Resiliência de fontes** | erro → cópia velha quando há | *single-flight*, *retry* com *jitter* em erros transitórios, *circuit breaker* por fonte, contador de quota (brapi 500 mil/mês) visível em `SOURCES` | M |
| **Worker ↔ UI** | porta fixa 18100, sem token | porta dinâmica + token aleatório por sessão passado pelo Tauri; fecha requisições de outros processos e de sites (o filtro de `Host` barra *DNS rebinding*, mas um site ainda consegue disparar GETs simples ao `127.0.0.1:18100` que gastam quota) | S |
| **Criptografia do cofre** | construção própria (HMAC-SHA256 em modo contador + tag) | a construção é do tipo *encrypt-then-MAC* e parece correta, mas é caseira: testar com vetores e pedir revisão, ou trocar por AES-GCM | S |
| **Plataformas** | só Windows (LOCALAPPDATA, Credential Manager, MachineGuid, Job Objects, NSIS) | abstrair cofre de segredos e caminhos; builds macOS/Linux pelo Tauri | M–L |
| **Pré-processamento central** | cada cliente baixa e processa os zips da CVM | job noturno (GitHub Actions) que gera Parquet/JSON normalizados de dados públicos e publica num bucket com CDN barato (ex.: Cloudflare R2, sem custo de saída); o app baixa o pronto e cai para o processamento local se falhar | M |

---

## 6. Como tornar o app utilizável pelo público no longo prazo

1. **Licença de dados é o bloqueio nº 1.** Os planos baratos (EODHD, FMP, Finnhub, Sharadar, OpLab) são de **uso
   pessoal** e proíbem mostrar os dados a terceiros. Cotações da B3 exibidas a outras pessoas exigem contrato de
   *market data* com a B3 (inclusive para dados com atraso — confirmar a Política Comercial vigente).
   **Saída viável**: o app é *software*, não distribuidor de dados — cada usuário usa as **próprias chaves (BYOK)**,
   que é exatamente o desenho atual de `SOURCES` + cofre. O que nós servimos é só dado público (CVM, BCB, IBGE,
   Tesouro, SEC). Atenção: os dados abertos da CVM são **ODbL** — uma base derivada publicada (ex.: os fundamentos
   padronizados da seção 5) tem de levar atribuição e ser oferecida sob a mesma licença.
2. **Marca e visual.** O nome "PersonalBB", "Bloomberg-style", o sufixo "BZ Equity", aliases DES/GP/FA e o
   "ASKB-style" remetem diretamente à Bloomberg; o Modern copia o layout da NoFiting. Para uso público: novo nome,
   remover referências a Bloomberg da interface e do material, revisar *trade dress* com um advogado. Manter a
   atribuição exigida pela TradingView (logo "TV" do Lightweight Charts).
3. **Regulação (CVM e LGPD).** Ferramenta de dados e análise é permitido; **recomendação de investimento** (comprar/
   vender, preço-alvo próprio, "sinais" apresentados como recomendação) entra na Resolução CVM 20 (analista) e,
   se personalizada, na Resolução CVM 19 (consultor). Avisos claros em ASK, DRAW, ANOM e sinais. LGPD: contas, hash do
   dispositivo e o envio de dados à Anthropic no ASK pedem política de privacidade e consentimento.
4. **Licenciamento do próprio app.** Hoje o login é verificado pelo worker local (Python que vai junto no instalador):
   serve para uso privado, mas é contornável. Para um produto pago, os direitos devem estar no servidor (o que o
   servidor entrega — dados processados, IA hospedada, sincronização — é o que se cobra).
5. **Fontes com termos pessoais**: OpenSky só com autorização escrita e para quem a pediu; adsb.lol com limite diário;
   SEC exige um *User-Agent* com contato por usuário. Desligar por padrão o que não pode ser público.
6. **Arquitetura alvo**: *local-first* (privacidade, custo de servidor perto de zero) + serviços opcionais na nuvem:
   contas (Supabase, já existe), sincronização cifrada, dados públicos pré-processados via CDN, IA com a chave do
   usuário. Versão web só depois — multiusuário no servidor exige autenticação, limites e licenças completas.
7. **Sustentabilidade**: núcleo gratuito com BYOK + plano pago pelos serviços de nuvem (sincronização, dados
   pré-processados, alertas no celular). Documentação, guia de primeiros passos e canal de suporte entram no plano.

---

## 8. Provedores de dados baratos ou gratuitos (orçamento R$ 500–800/mês)

Pesquisa de 2026-11-02, continuação de `docs/paid-data-sources.md`, conferida por uma segunda rodada de checagem.
**Limitação**: os sites dos fornecedores não abriram nesta sessão (rede), então a maior parte dos preços veio de
trechos de busca. Rótulos: **[P]** página oficial vista só pelo trecho de busca, **[D]** página aberta em 28/10,
**[G]** conferido no GitHub/PyPI, **[T]** terceiros, não verificado.
**Premissas**: orçamento **mensal recorrente**; totais com e sem o brapi; câmbio **R$ 5,60/US$** = PTAX de 30/10
(R$ 5,42) + IOF de 3,5%.

### 8.1 Grátis primeiro (maior ganho por real)
| Fonte | O que acrescenta | Rótulo |
|---|---|---|
| **NEFIN-USP** | fatores de risco brasileiros diários (Mkt, SMB, HML, WML, IML, Rf), custo de capital por setor, IVol-BR, curva de juros; há um carregador `nefin` 0.1.0 no PyPI (set/2026) **de terceiro, não oficial**; termos de redistribuição dos dados não encontrados | [G] |
| CVM — CDA, informe diário de fundos, informe mensal de FII, FRE, IPE (ratings, transcrições) | "quem detém a ação", fluxo de fundos, FIIs a fundo, governança, ratings e calls | [P] (ODbL) |
| BCB IF.data (Olinda) | balanços de bancos e instituições financeiras | [P] (ODbL) |
| Tesouro Transparente | preços e taxas do Tesouro Direto desde 2002 | [T] (ODbL) |
| Finnhub free, FINRA Reg SHO, Alpha Vantage free | consenso/surpresas EUA (já usado no `ERN`), *short volume* EUA, transcrições EUA | [D] |

### 8.2 Pacotes que cabem no orçamento (todos **só uso pessoal** — compatível com o app privado)
Totais **incluindo** o brapi Pro anual (R$ 116,66/mês) que você já paga.

| Pacote | Itens | Total/mês | O que destrava |
|---|---|---|---|
| **1 — Fundamentalista** (recomendado) | brapi Pro + **EODHD Fundamentals** (US$ 599,90/ano) [P] + **EarningsCall Starter** anual (US$ 48/mês) [D] | **≈ R$ 665** | consenso, revisões, preço-alvo e *ratings* (EUA verificado; `.SA` só alegado), fundamentos globais, calendário de resultados, eventos econômicos com consenso, transcrições das ADRs brasileiras (ABEV, SBS, WEGZY, PBR) |
| **2 — Quant/backtest** | brapi Pro + EODHD EOD+Intraday (US$ 299,90/ano) [D] + **Sharadar** Bundle histórico completo (US$ 499/ano; PIT dos EUA com deslistadas) [D] + **OpLab PRO** (R$ 154,17/mês anual; B3 em tempo real, latência da API não verificada) [D] | **≈ R$ 644** | EOD global 30+ anos, intraday, base dos EUA sem viés de sobrevivência, B3 em tempo real |
| **3 — Equilibrado** | brapi Pro + **EODHD ALL-IN-ONE** (US$ 999,90/ano) [P] (+ opcional Sharadar 5 anos US$ 199/ano [D]) | **≈ R$ 583** (≈ R$ 676 com o opcional) | tudo do pacote 1 sem transcrições + EOD global + intraday |

**Tempo real B3 para uso pessoal**: além do OpLab, o **MetaTrader 5 de corretoras brasileiras** costuma ser gratuito
para clientes (disponibilidade por corretora a confirmar). A IBKR **não** oferece B3 a residentes no Brasil
(comunicados de dez/2025 e ago/2026) [P].

**Recomendação**: pacote 1, começando com **um mês** de EODHD (US$ 59,99) para testar se `.SA` traz mesmo
`Earnings`/`AnalystRatings` antes de anualizar; somar NEFIN e os dados CVM (grátis) já implementados nesta rodada.

### 8.3 Licenças (relevante só se um dia o app for aberto)
Os planos acima proíbem mostrar dados a terceiros (EODHD exige licença comercial: interno ~US$ 399/mês, Enterprise
~US$ 2.499/mês [P]; FMP, Finnhub, Sharadar, OpLab, Alpha Vantage, Twelve Data: só por acordo). A brapi aceita
exibição dentro do seu produto, mas diz **não ser distribuidora licenciada da B3** [P]; e a Política de Consumo da B3
inclui o **fim de dia** na definição de dado *delayed*, que tem tarifa de distribuição [P]. Como o app ficará privado,
isso não bloqueia nada hoje; está registrado para o futuro.

---

## 9. Comparação com o mercado

### 9.1 Concorrentes (preços de 2026-11-02; terminais institucionais são estimativas de terceiros)

| Produto | Preço | O que tem que o PersonalBB não tem |
|---|---|---|
| Bloomberg Terminal | ~US$ 32 mil/ano por assento [T] | rede IB, BVAL, tempo real multi-bolsa licenciado, BQL/BQuant, Bloomberg Intelligence, notícias próprias, EMSX |
| LSEG Workspace | ~US$ 12–24 mil/ano [T] | I/B/E/S, StarMine, Reuters, Datastream, CodeBook |
| FactSet | ~US$ 12–40 mil/ano [T] | estimativas e fundamentos próprios, *ownership*, *supply chain*, transcrições |
| S&P Capital IQ Pro | ~US$ 13–30 mil/ano [T] | empresas fechadas, base de M&A, ratings S&P |
| Koyfin | US$ 39–299/mês (anual) [T] | dashboards com estimativas e transcrições, fundos/ETFs globais |
| TradingView | US$ 12,95–199,95/mês (anual) [T] | tempo real licenciado, Pine Script, alertas no servidor, corretoras integradas |
| OpenBB Workspace | Community grátis; Lite ~US$ 2.400/ano [T] | copiloto de IA sobre dados próprios, widgets de qualquer backend |
| **TradeMap Pro** | R$ 349,90/mês no anual à vista (≈ R$ 409/mês no mensal) [P]; há também uma linha nova "Plus/Pro" de R$ 29,90–49,90 com roteamento de ordens [P] | **estimativas e preços-alvo de casas de research** (o único no varejo BR), opções, gráficos TradingView |
| Status Invest | grátis; Bull ~R$ 21,90/mês [T] | comunidade, proventos, carteira (sem API) |
| ProfitChart (Nelogica) | varia por corretora | tempo real B3 com livro/*times & trades*, roteamento de ordens, automação |
| Economatica, Comdinheiro, Quantum Axis | sem preço público | bases históricas padronizadas da América Latina, fundos, Excel/API |
| Fiscal.ai, TIKR, GuruFocus, Simply Wall St | Fiscal.ai Pro US$ 39–49/mês [T]; TIKR Plus/Pro US$ 24,95/54,95 [P]; GuruFocus ~US$ 549/ano [P]; Simply Wall St ~US$ 131/ano [T] | IA sobre *filings*, estimativas, 13F de "gurus", valuation visual (foco EUA) |
| QuantConnect | Researcher US$ 84/mês ou US$ 888/ano [P] | backtest na nuvem com dados curados e *live trading* (sem B3) |

O que os caros vendem e nós não temos: **consenso de analistas**, **tempo real licenciado**, **rede/notícias
próprias** e **precificação de renda fixa/OTC**. Em dados oficiais brasileiros, opções históricas, proveniência e IA
integrada, o PersonalBB já empata ou supera os produtos brasileiros de varejo.

### 9.2 Onde o PersonalBB já está à frente de quase todos os concorrentes de varejo
- **Proveniência e *point-in-time***: cada número diz fonte, data de ingestão e, nos fundamentos, quando o mercado
  soube (`DT_RECEB`). Isso é raro em ferramentas de varejo, que mostram o dado mas não quando ele ficou público.
- **Profundidade em Brasil oficial**: CVM (DFP/ITR/IPE/FRE), BCB (SGS, Focus, PTAX), Tesouro, DI1, Copom, debêntures,
  FIIs/FIDCs/FIPs, empréstimo de ações — num só lugar e por teclado.
- **Quant local e reprodutível**: GARCH, HMM, fatores PIT, BTST/OBT, eventos, SNAP com hash — sem nuvem.
- **IA sobre os próprios dados** com citação ([Tn]) e teto de gasto diário.

### 9.3 Funções do Bloomberg que o PersonalBB não tem

| Função Bloomberg (mnemônico) | O que faz | Dá para fazer? | Como / por que não |
|---|---|---|---|
| Cotação em tempo real, livro (MBO/MBP), *times & trades* | nível 1 e 2 ao vivo | **Uso pessoal: sim. Público: só com licença B3** | MT5 de corretora (muitas vezes grátis), OpLab, Cedro, Nelogica; redistribuir exige contrato com a B3 |
| EMSX / TSOX / FXGO | envio de ordens, OMS/EMS | **Não** (escopo) | exigiria integração com corretora (FIX/API) e responsabilidades regulatórias |
| IB / MSG | chat e e-mail com centenas de milhares de assinantes | **Não** | o valor é a rede de usuários, não o software |
| BN / NI / TOP | jornalismo próprio em tempo real | **Não** | APIs baratas dão só título, metadados e trechos (Marketaux US$ 29–99; NewsAPI US$ 449, sem texto completo); texto completo exige licença com o veículo |
| EE / BEst / ANR | consenso de analistas, recomendações, preço-alvo | **EUA: barato; B3: não verificado** | Finnhub grátis (EUA) já usado no `ERN`; EODHD diz cobrir `.SA` (testar 1 mês) |
| BRC / BI | relatórios de corretoras e Bloomberg Intelligence | **Parcial** | substituto: resumos por IA de releases, transcrições e fatos relevantes (CVM) |
| BVAL / ALLQ / SRCH | preço avaliado de títulos, cotações de *dealers*, busca no universo de renda fixa | **Parcial** | debêntures (SND + ANBIMA acumulada dia a dia), Tesouro; sem BVAL nem universo global |
| CDSW / CDS | preços e modelos de CDS | **Não** (grátis) | sem fonte barata; no `GMM` a coluna de CDS soberano virou Cripto; aproximação grátis possível: EMBI+ Risco-Brasil (Ipeadata, conferir atualização e licença) |
| CRPR / RATC | ratings e mudanças | **Parcial, grátis** | relatórios de rating no IPE da CVM + extração por IA (seção 1.3) |
| MA | base de fusões e aquisições com termos | **Parcial, grátis** | fatos relevantes + CADE + EDGAR; sem valores padronizados |
| SPLC | cadeia de suprimentos | **Parcial** | FRE (clientes relevantes, quando divulgados) |
| ESG | notas e dados ASG | **Parcial, grátis** | FRE (seção ASG) |
| PORT + MAC3 | risco multifator, otimização com restrições, *compliance* | **Parcial** | `RISK`/`ATTR`/`EXPO`/`PORTOPT` existem; falta modelo de risco de fatores (NEFIN + PIT próprios) |
| OVML / OVDV / SWPM | precificação de derivativos exóticos, superfícies FX, swaps completos | **Parcial** | BS + DU/252, `SWAP`, `IVS` (pendente); exóticos e vol de FX fora do alcance barato |
| BQL / BQuant | consulta e pesquisa em Python sobre toda a base Bloomberg na nuvem | **Parcial** | `QL` (SQL local), `NB`, `notebooks/pbb.py`; base limitada ao que o usuário baixou |
| CACS / DVD | eventos corporativos completos | **Quase** | `DIV`, desdobramentos, agenda CVM; falta subscrição, OPA, incorporações num só calendário |
| Cobertura | ~35 milhões de instrumentos, décadas de histórico global | **Não** | o foco é Brasil + EUA + macro global |
| Bloomberg Anywhere / app | celular, B-Unit, suporte 24 h (HELP HELP), treinamento (BMC) | **Parcial** | notificações e uma visão móvel só de leitura (alertas, carteira) são viáveis |
| MGMT / BIO | administradores, biografias, remuneração | **Sim, grátis** | FRE da CVM |
| DDIS | distribuição de vencimentos da dívida | **Parcial** | notas explicativas + SND |
| IPO / ECM | calendário de ofertas | **Sim, grátis** | ofertas públicas da CVM |
| BTMM | monitor do mercado monetário | **Sim** | CDI, Selic, DI1, compromissadas (BCB) |
| ECO (surpresa) | real × consenso dos indicadores | **Sim (BR)** | Focus × divulgação; EUA exige fonte paga |
| EVTS (Bloomberg) | calendário de eventos com áudio e transcrição ao vivo | **Não** (ao vivo) | atenção: o `EVTS` do PersonalBB é estudo de eventos, outra coisa |

**Já equivalentes (em versão própria)**: Launchpad, monitores (W), DES, FA (FIN), GP (CHART), HP, DVD (DIV), CN/NI
(parcial), ECO/ECFC (CAL/FOCUS), WIRP, GC/YCRV (CURVE), YAS/BOND, OMON (OPT), WEI, MOST, GMM, HDS, MEMB, RELS, WACC,
EQS (SCREEN), BTST, PORT/PERF/RISK/ATTR (versões simples), ALRT, FLDS, BDP/BDH/BDS (XL), ASKB (ASK).

---

## 10. Robustez — avaliação por área

| Área | Pontos fortes (verificados) | Pontos fracos | Nota |
|---|---|---|---|
| **Testes** | 1.413 testes Python em ~21 s; `tsc` limpo; 32 testes TS | sem CI; testes dependem do ambiente (`PERSONALBB_MODE`); sem testes de UI de ponta a ponta nem de contrato com fontes reais | 7/10 |
| **Arquitetura** | worker só com a biblioteca padrão (instalação trivial, sem risco de dependências); módulos por função; fixtures rotuladas | monólito de 206 rotas registradas à mão (a Etapa 5 "sumiu" assim); schemas espalhados sem versão | 6/10 |
| **Dados** | proveniência ("fonte · ingerido"), selo de frescor, *point-in-time* com `DT_RECEB`, cópia velha quando a fonte cai, viés de sobrevivência declarado | dependência forte do brapi para preços; formatos de órgãos públicos mudam sem aviso; cache sem limite | 8/10 |
| **Segurança** | filtro de `Host` contra *DNS rebinding*, checagem de `Origin` nos POST, CSP restrita no Tauri, chaves no Credential Manager, bcrypt + bloqueio após 8 falhas, nunca põe URL com token em erro, console `QL` realmente só leitura, cofre com construção correta (nonce aleatório de 16 bytes, subchaves separadas, *encrypt-then-MAC*) | sem token UI↔worker; login só no cliente; upload grande em memória; o assistente ASK alcança rotas sensíveis (lista de usuários, URL do Jupyter com token); documentos XML/SVG servidos sem a CSP de *sandbox*; com login obrigatório e sessão inválida, cada requisição pode travar numa chamada de 20 s ao servidor de contas | 6/10 |
| **Interface** | consistente, densa, bilíngue, toda por teclado, temas, painéis livres com *snap*, ajuda por função | descoberta difícil (~104 mnemônicos), estados de erro sem ação, preferências só no `localStorage`, pequenos defeitos visuais (seção 3) | 7/10 |
| **Operação** | supervisor do worker no Tauri (sonda, reinício com espera, Job Object), Python embutido verificado por SHA-256 | sem atualização automática, sem assinatura, só Windows, log sem rotação, sem relatório de erros, sem backup | 4/10 |

## 11. Ordem sugerida

1. **Semana 1 (S)**: conectar a Etapa 5 (rotas + imports + teste de cobertura); corrigir `_isolation.py`; CI básico;
   rotação de log; timeout e mensagens em `api.ts`; defeitos visuais do `W`.
2. **Semanas 2–3 (M)**: telas de RBT/VTGT/PAIR/FCTR/SEAS; *single-flight* + limite de cache; backup automático;
   divisão do bundle; assistente de primeira execução.
3. **Mês 2 (M)**: dados gratuitos novos (CDA de fundos, informes de FII, ratings e transcrições do IPE, NEFIN);
   pré-processamento noturno + CDN; atualização automática e assinatura.
4. **Mês 3+ (L)**: decisões de produto público (nome, termos, BYOK, LGPD), builds macOS/Linux, sincronização de
   preferências, dados alternativos e nowcast.
