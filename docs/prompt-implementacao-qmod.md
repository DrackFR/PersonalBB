# Prompt: implementar a função QMOD no PersonalBB Terminal

Copie tudo o que está entre as linhas `=====` e cole no Claude Code, aberto na pasta `C:\Users\hypir\PersonalBB\repo`. As instruções de uso vêm depois do prompt.

=====

Você vai implementar a função **QMOD** no PersonalBB Terminal: o meu modelo quantamental de seleção e alocação de ações. A especificação está fechada. Não reinvente a metodologia; implemente a que está documentada e me pergunte quando ela não decidir algo.

## Leia antes de qualquer código

1. `docs/modelo-quantamental-v2.md` (versão 2.1). É a fonte da verdade: vetos, os 11 checks com regra operacional (seção 5.2), Valuation Score (seção 6), carteira-alvo com tetos e water-filling (seção 7), aporte (seção 8), manutenção e saída (seção 10), parâmetros (seção 11), fórmula consolidada (seção 12), mapeamento para o terminal (seção 14), roteiro (seção 15) e decisões fechadas (seção 16). O Apêndice A traz uma implementação de referência testada do núcleo (pontuação, vetos, filtro de compra, `water_fill`, aporte).
2. `research/qmod-backtest/` (se existir): o backtest de pesquisa que validou o modelo, com `README.md`. Use como referência para a lógica point-in-time e para os problemas de dados já descobertos. Ele usa pandas; o sidecar não pode.
3. Como uma função existente é montada de ponta a ponta. Use FCTR como modelo: `apps/desktop/src/functions/fctr.ts` (registro, `tails`, `usage`, `help` bilíngue, `render`), a rota correspondente no worker (`sidecar/src/personalbb_worker/brfactors.py` e o registro em `app.py`), `apidoc.py` e `sidecar/tests/test_apidoc_coverage.py`, e `nextsteps.ts` / `panels.ts`.
4. Os módulos de dados que o QMOD vai consumir: `sources/cvm.py` (DFP/ITR com `DT_RECEB`, `load_cadastro`), `research.py` (`facts(as_of=)`), `pitshares.py`, `ratios.py`, `dcf.py` (dívida líquida, D&A, FCO, capex), `dvdcal.py` e a rota de DIV (proventos), `liquidity.py` (ADTV), `sectorgroups.py` / `marketmap.py` (setor B3), `members.py` e `relsec.py` (governança), `comps.py`, `ledger.py` (posições), `decisions.py`, `thesis.py`, `tesouro.py` (NTN-B), `sources/ipe_feed.py`.

Antes de editar, **entre em plan mode e me mostre o plano**: arquivos novos e alterados, schema das tabelas, rotas, layout do painel e como cada um dos 11 checks será calculado ou preenchido. Só comece depois de eu aprovar.

## Restrições do repositório

- O sidecar é **Python só com biblioteca padrão** (`pyproject.toml` tem `dependencies = []`). Nada de pandas ou numpy em `sidecar/src`.
- **Point-in-time sempre:** todo dado da CVM entra com `DT_RECEB` como data de disponibilidade, e toda avaliação aceita `asof=AAAA-MM-DD`. Uma avaliação em uma data passada não pode usar nada recebido depois dela.
- Siga as convenções existentes: rótulos `[pt, en]`, `help` bilíngue, tabelas e temas do terminal, rotas documentadas no `apidoc` e cobertas pelo teste de cobertura.
- Testes no padrão de `sidecar/tests/` (unittest, isolamento de `_isolation.py`). `powershell -File scripts\dev.ps1 test` precisa passar no final de cada fase.
- Não mude o comportamento de outras funções. Se precisar alterar um módulo compartilhado (ex.: gravar `DT_CONST` em `load_cadastro`), faça a menor mudança possível e cubra com teste.

## Problemas de dados já conhecidos (trate explicitamente)

- **Volume do brapi:** `price_bar.volume` está na quantidade de ações da época, mas o preço vem ajustado para a base atual. Volume financeiro = volume × preço × produto dos fatores de eventos posteriores à data. Sem isso, empresas que desdobraram parecem menos líquidas (WEG em 2018 aparecia com metade do volume real).
- **Eventos não ajustados pelo brapi:** algumas bonificações e desdobramentos não estão em `share_events` nem no preço ajustado (Engie 12/2018 ×1,25; EZTec 04/2019 ×1,2; SLC 05/2019 ×2; Marcopolo 03/2024 ×1,2). Detecte saltos de preço que batem com mudanças redondas na contagem de ações do FRE, em dias sem queda de mercado. Mostre alerta no painel em vez de corrigir em silêncio.
- **Restituição de capital** (Bradespar 12/2021, em ações da Vale) aparece como queda de preço; precisa ser tratada como distribuição.
- **Reapresentações:** os ZIPs da CVM trazem só os números da última versão. Esses números valem a partir do `DT_RECEB` dessa versão. Use também a leitura do exercício anterior (`ORDEM_EXERC = PENÚLTIMO`) do DFP seguinte.
- **`CONTROLE_ACIONARIO`** do cadastro CVM reflete só o estado atual e tem erros (Eletrobras/AXIA ainda aparece como estatal). Use uma tabela datada editável: Eletrobras privatizada em 14/06/2022, Copel em 10/08/2023, Sabesp em 22/07/2024, BR Distribuidora/Vibra em 23/07/2019.
- **`DT_CONST`** (data de constituição) está no CSV do cadastro, mas `load_cadastro` não grava. Adicione a coluna.
- **Units** (SANB11, SAPR11, KLBN11): valor de mercado = preço da unit × ações totais está errado. Escolha a ação ON/PN mais líquida.
- **Bancos e seguradoras:** DL/EBITDA não se aplica. O check 6 usa Basileia quando houver dado; sem dado, fica "sem dado".

## Fases (cada uma termina com testes verdes e um resumo para mim)

**Fase 1: motor e fichas**
- `sidecar/src/personalbb_worker/qmod.py`: porte o núcleo do Apêndice A (stdlib), com `Params` lendo os padrões da seção 11.
- Tabela SQLite de fichas: empresa, data de referência, cada check e veto (sim / não / sem dado), valor medido, fonte, justificativa, autor (auto/manual) e versão. Histórico preservado a cada revisão.
- Rotas GET (lista, ficha) e POST (editar itens manuais, com validação).
- Painel `QMOD` (`apps/desktop/src/functions/qmod.ts`): lista com N, S, status (elegível / vetada / pendente / incompleta / nota baixa), filtros e edição dos itens manuais (checks 5, 8, 9b e 10 quando não automáticos; vetos).
- Testes: pontuação, status, vetos, ficha incompleta e compatibilidade com a v1 (α = 1, sem tetos → R$ 7.500 / R$ 2.500, como no teste do Apêndice A).

**Fase 2: checks automáticos**
- Calcule os checks 1, 2, 3, 6, 7, 9a e 11 a partir dos dados point-in-time, com o valor medido visível (ex.: "ROE mediano 5a = 14,2%"). Os checks 4 e 10 vêm de tabelas e proxies (seção 5.3 e receita no setor).
- Crescimento real com IPCA (SIDRA 1737 já está em `macro_obs`).
- Testes com dados sintéticos para cada regra e para os casos de borda da seção 5.2 (PL negativo, caixa líquido, EBITDA negativo, lucro-base ≤ 0, financeiras).

**Fase 3: valuation**
- Métricas da seção 6.1, percentis entre pares (setor com ≥ 5 empresas, senão o grupo) e no histórico próprio de 60 meses; V com no mínimo 2 métricas.
- Graham* e Bazin* (seção 6.3) com NTN-B de `tesouro.py` na data de referência, exibidos só como referência (`ancora_absoluta = False`).
- Testes de percentil, empates e falta de dado.

**Fase 4: carteira e aporte**
- Leia posições do LEDGER. Calcule a carteira-alvo (water-filling com tetos de 25% / 40%) e o aporte em reais (seção 8), com ordens em ações inteiras, ordem mínima e caixa residual.
- Mostre por empresa: alvo, atual, gap, motivo de não comprar (V baixo, acima do teto, nota, veto) e alertas de saída (seção 10.2).
- Botão para registrar o aporte em `decisions` com os parâmetros usados. **Não envie ordens.**
- Comando: `QMOD APORTE 1000` simula um aporte de R$ 1.000.

**Fase 5: backtest e relatório**
- `QMOD BT` roda o backtest da versão automatizável, como em `research/qmod-backtest/`, em stdlib, usando o universo PIT quando o COTAHIST estiver importado (como o FCTR faz). Com só o universo de hoje, mostre o aviso de viés de sobrevivência.
- Saída: curva de patrimônio (TWR), tabela de métricas contra igual-ponderada, Ibovespa e CDI, e spread por critério.

## Definição de pronto

- `scripts\dev.ps1 test` verde; nova rota no `apidoc`; `help` bilíngue completo.
- O exemplo numérico da seção 9 do documento reproduz exatamente (alvos, aportes, R$ 322 de caixa).
- `QMOD` abre em menos de 3 s com dados em cache; a primeira execução pode baixar arquivos da CVM com barra de progresso.
- Um `docs/qmod.md` curto explicando como usar.

Ao terminar cada fase, me diga o que ficou pronto, o que ficou de fora e qualquer decisão que você tomou e que não estava no documento.

=====

## Como fazer funcionar

**1. Antes de colar o prompt**
- Confirme que `docs/modelo-quantamental-v2.md` e `research/qmod-backtest/` estão no repositório. Eu já salvei os dois.
- Faça um commit (ou crie um branch) do estado atual, para poder comparar e desfazer: `git checkout -b feat/qmod`.

**2. Rodar o Claude Code**
- Abra um terminal na pasta do repo e rode `claude`.
- Cole o prompt. Ele vai entrar em plan mode e mostrar o plano. Leia com calma, principalmente o schema da ficha e como cada check é calculado, e aprove ou corrija.
- Deixe uma fase terminar por vez. Ao fim de cada fase, rode você mesmo `powershell -File scripts\dev.ps1 test` e abra o app para ver o painel.

**3. Usar no terminal**
- Suba o worker e a interface como de costume (`scripts\dev.ps1 worker` e `scripts\dev.ps1 desktop`, ou o app instalado).
- Digite `QMOD` na linha de comando. Na primeira vez ele calcula os checks automáticos de todas as empresas, o que pode demorar por causa dos arquivos da CVM.
- Abra a ficha de cada empresa que te interessa e preencha os itens manuais: boa gestão, inovação, clientes relevantes e vetos, com fonte e justificativa. Sem os vetos avaliados, a empresa fica "pendente" e não recebe aporte. É de propósito.
- Para um aporte: `QMOD APORTE 1000`. Confira os motivos de cada empresa, e registre o aporte só depois de executar as ordens na corretora.

**4. Refazer o backtest sem viés de sobrevivência**
- Baixe manualmente os arquivos COTAHIST anuais da B3 (2013 em diante) e importe com a função `IMPORT` do terminal.
- Rode `QMOD BT`. Com o COTAHIST, o universo passa a incluir as empresas que saíram da bolsa. Esse é o teste que realmente confirma ou derruba a tese.
