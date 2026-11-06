# Camada point-in-time (PIT) e porte da v2.1 para a etapa 0

Código: `pipeline/pit.py` (só biblioteca padrão, Python 3.10+, bases abertas só para leitura), `etapa0/` (sinais, motor e linha de comando da etapa 0) e `tests_pit/`. Especificação: rascunho da rc5 (`spec_rc5_rascunho.md`). **Nenhum retorno, benchmark ou desempenho foi calculado.** A simulação da etapa 0 está pronta, mas não foi executada: só roda com `--liberado-rc5`, depois do registro da rc5 e das aprovações, e passa por `trava.checa_janela`.

## 1. API de `pit.py`

Todas as funções recebem t (`'AAAA-MM-DD'` ou `date`) e só usam o que se sabia em t.

| Grupo | Funções | Regra de data |
|---|---|---|
| Calendário | `sessoes`, `sessao_ate`, `proxima_sessao`, `fins_de_mes` | pregões do COTAHIST |
| Universo | `universo(t)` → `{cd: Membro}` com `incluida`, `motivo`, `instrumento` (ISIN), `ticker`, `via_unit`, `vol_medio_63`, `limiar`, `n_dfp`, `flags`, `instrumentos` | 252/63 pregões até t |
| Units | `unit_composicao`, `unit_historico` (formação, mudança, desmembramento), `unit_propria` | FCA com `disponivel_em < t` |
| Preços | `preco(isin, t, compra)` (compra: só CODBDI 02), `negocio`, `liquidez`, `negociou_em` | negócio até t |
| Quantidades e MC | `acoes_circulacao(cd, t)`, `mc(cd, t)` | DFP/ITR `dt_receb < t`; FRE `disponivel_em < t`; eventos com data-ex ≤ t |
| Fundamentos | `ttm`, `anual(cd, ano, t)`, `balanco`, `documentos`, `n_dfp`, `ultimo_exercicio`; `dividendos` = −`dividendos_pagos` do DFC | `dt_receb < t`; TTM `dt_disp < t` |
| J2 | `j2(cd, t)` → `j2a`, `trava_j2c`, `j2b`, `alerta`, `j2b_repetida`, `classes`, `trecho`, `alertas` | relatório `dt_receb < t` |
| Cadastro | `setor`, `situacao` (com J8), `controle`, `fundacao`, `cancelamento`, `registro` | intervalos PIT: `disp_ini < t ≤ disp_fim` |
| Eventos | `eventos(de, ate, cd)`, `eventos_conhecidos(t)`, `proventos_pagos`, `saidas(t)`, `saida_empresa` | via `eventos_sim.carrega_para_sim`; data-ex ≤ t; caixa no pagamento |
| Macro | `ipca(t)`, `limiar_liquidez(t)`, `taxas(t)`, `cdi_taxas`, `cdi_fator`*, `ibov`, `serie_ibov`* | IPCA `disponivel_em ≤ t`; Tesouro `data ≤ t` |

\* chamam `trava.checa_janela`.

## 2. Decisões da camada PIT

| # | Ponto | Decisão | Motivo |
|---|---|---|---|
| P1 | D+1 | Documento da CVM só com `dt_receb < t`; FCA/FRE com `disponivel_em < t`; DT_CANCEL `< t`. Intervalos do cadastro valem em `disp_ini < t ≤ disp_fim` | Seção 3.1; data sem hora |
| P2 | IPCA | Índice com `disponivel_em ≤ t`. O IPCA de set/2026 do limiar é constante do protocolo | Seções 3.2 e 13.1. É o único dado posterior a t usado; o teste de futuro não o perturba |
| P3 | Classes | ON = ON*; PN = todas as preferenciais (PNA, PNB…); unit = ISIN `UNT`/`CDAM` | Regra 1 fala de ON/PN |
| P4 | Unit própria | ISIN de unit vinculado à empresa, código de emissor do ISIN igual ao das ON/PN dela e, se legível no FCA de t, composição só de ON/PN. Sem composição legível em t, entra pelo ISIN, marcada | BPAC11 só tem composição legível no FCA de abr/2021; ALUP11 em 2018–2019 |
| P5 | Empresa de cada ISIN | `eventos.papel` (identidade, sem valores). Vínculo de baixa confiança fica marcado | O FCA não tem ticker antes de 2018 |
| P6 | Candidatas e motivos | Empresas com algum negócio em ON/PN/unit nos 252 pregões. Motivo = 1ª regra que falha (`sessoes_252`, `volume_63`, `dfp_menos_de_3`, `sem_on_pn_unit_propria`); papel sem empresa: `sem_vinculo` | — |
| P7 | Classe negociada | Maior volume CODBDI 02 nos 63 pregões (empate: ação antes de unit) | Seção 3.2 |
| P8 | Regra 3 | Exercícios distintos com DFP com números recebido antes de t | — |
| P9 | N, fontes | Composição do capital (2020+) quando já houver alguma em t; antes, FRE: capital integralizado − tesouraria do fim do último exercício informado (versão mais recente). Tesouraria ausente = 0, marcada; com mais de 2 anos, marcada | Seção 3.4; 265 de 5.745 empresas-mês amostradas sem tesouraria |
| P10 | N, referência | FRE: data de chegada (a data de aprovação do FRE não muda com desdobramentos: MDIA3 2017). Eventos aprovados até a aprovação do capital e com data-ex posterior já estão no número; até a data-ex, a razão do FRE os desfaz. Composição: `dt_refer`; se a leitura só concilia contando os eventos até a chegada, vale a chegada (CPLE 2021: DFP de 2020 entregue com a quantidade de depois do desdobramento) | Sem isso, os eventos seriam contados duas vezes |
| P11 | N, reconciliação | Cada leitura é comparada com a aceita, as duas levadas à data de chegada da nova. Fora de [0,67; 1,5]: tenta ×1000 (composição em milhares); depois, a anterior em milhares; senão descarta e marca. Duas descartadas seguidas que concordam entre si viram nova base, marcada | ~1/3 das composições vêm em milhares (Itaú, Taesa, Vale). Aumentos de capital sem evento (Taesa 2012, Gafisa, Log) deixariam N congelado para sempre |
| P12 | MC | Preço: último fechamento até t, qualquer CODBDI. ISIN da classe: dos que negociaram em 21 pregões, o de maior volume. Várias PN: um preço (a de maior volume) para o total de PN, marcado. Classe sem negócio em 21 pregões: incerto, preço implícito na unit; sem unit utilizável, último preço, marcado. Classe nunca negociada: preço da outra classe, marcado | A composição do capital só dá o total de PN |
| P13 | TTM | Período mais recente com `dt_disp < t`; `dfp` ou `itr_padrao`, senão `itr_comparativo` (marcado). Uma base por período: a de `documento.basis`, usando `ttm.basis` (coluna que já existe na base nova). Itens de um período só | Seção 3.3; pedido da coordenação |
| P14 | Anual | A leitura mais antiga disponível: o próprio DFP; na falta, a coluna comparativa do DFP seguinte. Período em duas bases (esquema futuro): a consolidada | Regra da v2.1 e de cvm.py |
| P15 | J2 | Último relatório por `dt_refer` (empate: `dt_receb`). J2a prevalece sobre J2b | Seção 4 |
| P16 | Setor | `setor_base` (sem o prefixo de holding) | Igual a `sector_of` da v2.1 |
| P17 | Taxas | Distância em dias até t + 10 anos (29/02 → 28/02); empate → sem cupom, depois o vencimento menor; sem cotação → último dia anterior | Seção 6.3 |
| P18 | CDI | Fator = Π(1 + taxa) dos dias úteis bancários em [d0, d1) | Seção 9.1 (63 feriados só da B3) |
| P19 | Saídas | Por classe, de `carrega_para_sim` (corrigido em 03/11: as saídas em dinheiro documentadas sem DT_CANCEL, como ELPL3 e CIEL3, já chegam por ele). A leitura de `saida_papel` ficou como conferência sem efeito na base atual | Seção 3.6 |
| P22 | Capex dos sinais (esclarecimento da rc5) | `capex` = capex (imobilizado/intangível) + `capex_contrato` (ativo de contrato e ativo financeiro/indenizável de concessão, CPC 47/ICPC 01) em `ttm` e `anual`, para todos os usos (D2, V, valuation da seção 6.3, FCF/MC da etapa 0); o valor original fica em `capex_imobilizado`; marcado `capex_contrato` quando não é zero | Distribuidoras e concessionárias pareciam não investir, e o caixa após investimentos ficava inflado |
| P21 | ISIN com dois emissores | Ticker de segmento de `papel_segmento` (JSLG3_ANT) mapeado ao ISIN | Base de eventos de 03/11 |
| P20 | Preços carregados | ISINs de `papel` e ISINs de destino de eventos (BDRs recebidos) | `eventos_sim` pede os BDRs no mercado |

As decisões P4 e P9–P12 (unit pelo código de emissor, ×1000, nova base com duas leituras concordantes, data de chegada do FRE, regras de classe no MC) foram aceitas pela coordenação para a rc5 e seguem marcadas nos dados.

## 3. Etapa 0 (`etapa0/`)

`sinais.py` porta `bt/src/backtest.py` (`checks`, `leaders`, `metrics_panel`, `v_scores`) e `motor.py` porta `simulate`; `water_fill` vem de `bt/src/qv2.py` sem mudança. `rodar.py sinais` foi executado (só sinais): 9 revisões de junho, 24.539 notas V. `rodar.py simular` não foi executado.

| # | Ponto | Decisão | Motivo |
|---|---|---|---|
| E1 | Motor | Motor próprio, com a semântica de eventos de `qmodv3/sim.py` (tipos, ordem no dia, desdobramento, troca de código, incorporação, espécie, frações da saída) | `sim.py` tem as regras de carteira da v3 (reserva, limites de 10%, 5 ordens, IR, ações inteiras), não as da v2.1 |
| E2 | Execução (decisão da coordenação, rc5) | Principal (padrão): a da v2.1, no fechamento do próprio fim de mês t (`execucao='fechamento_t'`); compra só com negócio no CODBDI 02; sem negócio em t, a ordem segue para os pregões seguintes (compra cancelada depois de 10, venda pendente). Sensibilidade relatada: seção 3.1 (`secao31`, 1º pregão depois de t) | A etapa 0 mede o efeito dos dados com a v2.1 sem mudanças |
| E3 | Regras mantidas | Ações fracionárias, custo de 0,1%, sem IR, venda por concentração (35% → 25%) que financia as compras do mês; no pregão, vendas antes das compras e compra limitada ao caixa | v2.1 sem mudanças, sem caixa negativo |
| E4 | Patrimônio | W inclui proventos a receber (que não financiam compras) | A v2.1 creditava na data-ex |
| E5 | Proventos | A receber na data-ex, caixa no pagamento, JCP líquido de 15%. Estimados nos cenários base, 50% e zero (`cenario_estimados`, padrão base). Saídas sem documento: `cenario_saida` | Seções 3.5 e 3.6 |
| E6 | Check 2 | Exercícios L−4…L com dividendos+JCP pagos no DFC > 0 em ≥ 4; indefinido se faltar um DFP ou se o 1º negócio for depois de 31/01 de L−4 | Regra PIT dos sinais |
| E7 | dy das financeiras | DFC 12 meses / MC | Idem |
| E8 | MC | `pit.mc` (ON+PN), não o preço de um código × ações totais | Correção de dado |
| E9 | Capex | Capex dos sinais da camada PIT (abaixo, P22). Sem capex e sem capex de contrato → FCF/MC ausente (a v2.1 usava zero) | cvm.py: sem linha de capex = inconclusivo |
| E10 | Bancos (decisão da coordenação, rc5) | Plano de contas de banco, sem receita na base: check 3 só pelo lucro dos controladores (definido se houver lucro); check 10 pelo maior lucro dos controladores entre os bancos do mesmo setor PIT. O check 6 segue não aplicável | Sem isso, os checks 3 e 10 ficavam indefinidos ou mudavam de natureza |
| E11 | Controle estatal (decisão da coordenação, rc5) | FCA PIT ∪ lista manual da v2.1, com a CESP no código 2577 (a v2.1 usava 26620) e a Telebrás (11258) incluída. Com a lista corrigida, a única diferença restante nas revisões é o atraso do FCA na privatização (Eletrobras 2022, Copel 2024, Vibra 2020), em que a união mantém estatal até o FCA mudar. Opções `--modo-estatal fca` e `manual` | Pedido do brief |
| E12 | Check 7 | Volume diário de todas as classes e units, todos os CODBDI mantidos; média nos pregões com negócio entre os 63; ≥ 40 pregões | Regra da v2.1 |
| E13 | Histórico de V | Painel desde jun/2013 (insumo de sinal, sem retorno). Pares e histórico próprio só das empresas de U_t | A janela reservada entra só como insumo |
| E14 | Código da empresa | Regra da v2.1 (maior volume, sem units quando há ON/PN) nos 63 pregões antes de cada junho; troca de código move o código; posições por ISIN somadas por empresa (trocar o código não força venda) | Seção 12.1 |
| E15 | Saída e incorporação | A empresa deixa de receber compras quando sai a classe em que compra. Ações recebidas são vendidas, salvo se a adquirente estiver no alvo. BDR recebido é posição própria | Seções 3.5 e 3.6 |

## 4. Testes

| Arquivo | Resultado |
|---|---|
| `test_pit.py`: bancos e controle estatal da etapa 0; D+1 (CVM, FCA, FRE), IPCA (15/06/2019 num sábado), CDI no feriado só da B3 (25/01/2019), vencimento mais próximo (28/06/2019; empate NTN-B × NTN-B Principal em 15/05/2025; sábado), universo jun/2019 com BPAC e TAEE, N antes e depois de 2020 com tesouraria (Banco do Brasil), escala ×1000 e bonificação (Itaú), MC com PN pouco negociada (Iguatemi, jun/2022), classes do J2, saída documentada sem DT_CANCEL (ELPL3 a R$ 49,39; CIEL3 a R$ 5,82), avaliação no dia do evento (ITUB4, 21/11/2018), trava | 16/16 |
| `test_etapa0_motor.py` (sintético): execução no pregão seguinte, compra só no lote-padrão e cancelamento, CDI no feriado, proventos a receber e cenário 50%, saída documentada, troca de instrumento sem venda, desdobramento com venda pendente, execução principal no fechamento de t | 8/8 |
| `test_futuro.py`: 30 pares (empresa, t) aleatórios no desenvolvimento; toda linha posterior a t perturbada numa cópia das 5 bases; todos os acessores e os sinais da etapa 0 iguais | ver `tests_pit/futuro30.log` (o IPCA de set/2026, constante do protocolo, não é perturbado) |
| `contagem_universo.py` → `contagem_universo.csv` | 101 fins de mês |

## 5. Universo por fim de mês (média do ano, desenvolvimento)

| Ano | Meses | Incluídas | Só por units | Unit é a classe negociada | Excl. 200/252 | Excl. volume | Excl. < 3 DFP |
|---|---:|---:|---:|---:|---:|---:|---:|
| 2018 | 7 | 132 | 8,7 | 10,0 | 108 | 69 | 6,4 |
| 2019 | 12 | 144 | 7,2 | 9,0 | 105 | 62 | 3,9 |
| 2020 | 12 | 159 | 4,7 | 9,8 | 105 | 51 | 2,8 |
| 2021 | 12 | 171 | 4,3 | 9,5 | 122 | 53 | 12,8 |
| 2022 | 12 | 184 | 4,3 | 9,0 | 90 | 69 | 20,4 |
| 2023 | 12 | 193 | 4,5 | 8,5 | 81 | 72 | 6,7 |
| 2024 | 12 | 186 | 5,0 | 9,0 | 76 | 78 | 0,2 |
| 2025 | 12 | 171 | 5,1 | 9,0 | 85 | 80 | 0,0 |
| 2026 | 10 | 163 | 5,0 | 9,0 | 84 | 81 | 0,4 |

Elegíveis da v2.1 nas revisões de junho (de U_t): 73, 84, 85, 101, 100, 105, 111, 111, 114 (2018–2026, com as regras de bancos e o controle estatal corrigido), das quais 3 a 5 entram no universo só pelas units.

## 6. Ambiguidades da especificação diante dos dados

1. **Unit sem composição legível** (BPAC11 até abr/2021): a seção 3.2 exige "só ações da própria empresa", e em t só o ISIN mostra isso.
2. **Composição do capital em milhares** em cerca de 1/3 das leituras: a reconciliação da seção 3.4, ao pé da letra, descartaria essas leituras.
3. **Aumento de capital sem evento registrado:** "descartar a leitura" sem prazo congela N. Adotada a nova base depois de duas leituras concordantes.
4. **Data de referência de N:** a seção 3.4 diz "eventos entre a referência do documento e t", mas o FRE só tem a data de aprovação do capital, e DFP/ITR entregues depois de um desdobramento já trazem a quantidade nova.
5. **MC com várias PN ou classe não listada:** a fórmula soma ON e PN com um preço por classe.
6. **Etapa 0 × units:** a regra da v2.1 ("sem units quando há ON ou PN") manda comprar BPAC3 (155 pregões em 252) e TAEE4, embora essas empresas só estejam no universo por causa das units.
7. **Execução da etapa 0:** decidida (principal no fechamento de t; seção 3.1 como sensibilidade).
8. **Bancos na v2.1:** decidido (checks 3 e 10 pelo lucro dos controladores).
9. **`eventos_sim.carrega_para_sim`:** corrigido pela camada de eventos; a reposição na camada PIT virou conferência.
10. **Fundamentos:** base de 03/11 00:48 (regra final do J2, TTM dos bancos na base do ITR via `item_outra_base`, correções de provisões, capex e D&A; seção 6 regenerada). `pit.ttm` usa a base de cada período (`_basis`); o TTM do lucro dos controladores de Itaú, Bradesco e BB existe em jun/2021, dez/2022 e set/2024 (Bradesco e BB em dez/2022 por `itr_comparativo`, marcado, na troca de base individual → consolidada). Testes refeitos: `test_pit` 17/17, motor 8/8, futuro 30/30. Sinais da etapa 0 regenerados.
