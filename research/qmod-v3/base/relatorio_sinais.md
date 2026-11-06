# Sinais e estratégia da v3 (camada de sinais)

Código: `qmodv3/sinais.py` (só biblioteca padrão, Python 3.10+). Especificação: 3.0-rc5, mais a emenda rc6 da revisão externa 7 (itens 1 a 3, recebida durante o trabalho; o texto da spec ainda não chegou). Testes: `tests_sinais/`.

Os dados vêm só de `pipeline/pit.py`, e de `eventos_sim` através dele. **Nenhum retorno, benchmark ou desempenho foi calculado.** A única simulação foi o teste de fumaça: 3 meses, com fechamentos sintéticos constantes. A spec, `pipeline/`, as bases, `tests/` e os outros módulos de `qmodv3` não foram alterados; os 56 casos de mecânica continuam passando.

## 1. API

| Objeto | O que faz |
|---|---|
| `Config` | Todas as chaves e parâmetros das seções 12.1 e 13.1. Presets: `Config.etapa1()` (base: D1+D3, todas as elegíveis, pesos iguais, sem trava, reserva A) e `Config.completo()` (D1–D5, trava, reserva C). Campos principais:<br>• Q: `dims_ativas`, `pesos_dim`<br>• seleção: `N` (None/40/20/30/50/15/25), `q_entrada`/`q_saida`, `peso_q`, `v_min`<br>• pesos: `pesos` (`iguais`/`inv_vol`), `janela_vol`<br>• trava: `trava`, `trava_limiar`, `trava_janela`, `beta_janela`, `trava_origem`<br>• reserva: `reserva` (A/B/C), `etapas`, `mu`/`mu_commodities`, `ms_extras` (False só na etapa 7)<br>• experimento 8: `bloqueio_absoluto`, `g_cap_real`<br>• taxas: `k_desloc` (±2 p.p.), `erp`, `spread`, `aliquota`, `g_real`<br>• J5: `j5_base` (a/b/c/d), `j5_fallback` (a/nenhum), `fonte_j5`; `trava_retorno_total`<br>• J4/J5/J7, `min_grupo`, janelas, `custo`, `aporte` |
| `configs_etapa(corrente, etapa)` | [(rótulo, Config)] da camada e dos vizinhos das etapas 2a–8. Também aceita `"6B"` (reserva com calendário) e `"k"` (k ± 2 p.p.) |
| `params_sim(cfg)` | `Params` do `sim.py` (reserva none/calendar/trigger, etapas, custo, V mínimo, aporte) |
| `Sinais(pit, cfg)` | `.ficha(cd, t)`: todos os sinais da empresa em t. `.mes(t, extras)`: devolve um `Painel`. Também `.sinais_j`, `.residuo`, `.volatilidade`, `.acoes_comparaveis` |
| `Painel` | Recebe as fichas de U_t ∪ extras e calcula:<br>• `ranks` (percentil no grupo de cada métrica)<br>• `dims`, `Q_raw`/`Q`, `V_raw`/`V`, `C`<br>• `P` (U_t sem eliminatório) e `E` (elegíveis)<br>• `q_para(ativas)`, `grupo_rank(cd, m)`<br>• em cada ficha: `exclusao` (motivos) e `cobertura` |
| `selecao(painel, prev, cfg, N)` | L_t por código CVM (`selection.build_list`, com a tabela de grupos datada `GRUPOS`) |
| `sinais_para_sim(...)` / `estrategia(cfg, pit)` | `strategy(dia, sim) -> dict` no contrato de `Sim.run`, com chaves por ISIN |
| `monta_mercado(pit, d0, d1, hash)` | `Market` de `sim.py` (descrição abaixo). Chama `trava.checa_janela` |
| `prepara_simulacao(...)` | `Sim` montado e não rodado |
| `contagens(painel)` | Contagens do mês |

**Ficha**, por empresa e t:

- universo e instrumento (classe negociada, unit);
- setor PIT, macrogrupo e classe (`nf`/`banco`/`seguradora`);
- `J` (J1–J9, J2b, J2c, J2b repetida e alerta), cada sinal com valores e `None` = não avaliável;
- `elim` e `elim_motivos`; `trava_compra`; `info_ok` e `info_faltas`;
- métricas `m` e yields `vm`, com o motivo de cada ausência;
- `val`: taxas, WACC, NOPAT e ROIC normalizados, VC⁰, VCᵍ, MS, valuation reverso, bloqueio do experimento 8 e estresse;
- `MS`, `mu`, `stress_ok`;
- trava: β̂, β de Blume, ε, disparo, `G` e estado;
- `vol`, `mc`, `mc_identificacao`, flags e insumos (séries anuais e ações por exercício).

**`monta_mercado`** monta o `Market` com:

- fechamentos por ISIN (todos os CODBDI), mais `close_compra` (só CODBDI 02);
- IBOV, com os 3 pregões ausentes da fonte repetindo o fechamento anterior;
- CDI por pregão, composto até o pregão seguinte, inclusive feriados só da B3;
- eventos e saídas por ISIN;
- fins de mês.

## 2. Escolhas de interpretação

| # | Ponto | Escolha | Motivo |
|---|---|---|---|
| I1 | Financeira | Plano `banco`/`seguradora` do documento. Holdings no plano comercial (Itaúsa, BB Seguridade, B3) usam a tabela 5.3 | Seção 5.4 fala de bancos e seguradoras. As métricas da 5.4 não existem no plano comercial |
| I2 | "Ranqueadas só entre financeiras" | Métricas e yields das financeiras têm nomes próprios (`f_*`). Nunca se misturam com as não financeiras, nem no recurso a "todas" | Seção 5.4 |
| I3 | Setor e macrogrupo | Duas grafias do mesmo setor CVM no mesmo mês ("Const. Civil…", "Máqs., Equip.…") foram unificadas. Macrogrupos:<br>• financeiras: Bancos, Arrendamento, Bolsas, Crédito Imobiliário, Factoring, Intermediação, Securitização, Seguradoras, Cooperativas<br>• reguladas: as 4 da seção 4<br>• commodities: as 6 da seção 6.3<br>• demais: o resto, inclusive "Sem Setor Principal", Reflorestamento e Pesca<br>Sem setor: financeira → financeiras; não financeira → todas | Sem a unificação, os grupos de pares se partiam |
| I4 | "Lucro" | Lucro dos controladores em J3, J7, D2, EY, ROE e LPA | Seção 3.3 lista essa conta |
| I5 | Médias de capital | ROIC/ROE TTM: média do balanço mais recente e do de 12 meses antes (mesma base); sem este, só o atual. Anuais: média entre os fins de a e a−1 | — |
| I6 | EBITDA, DL e caixa livre | EBITDA = EBIT + \|D&A\|; D&A ausente → EBITDA ausente. DL = dívida CP + LP − caixa − aplicações (dívida ausente = 0). Caixa livre = caixa + aplicações − restrito | Seção 3.3 |
| I7 | J5 com despesa financeira zero | Não dispara. Na D3, a cobertura vale 20 (EBIT > 0) ou 0 | Nada a cobrir |
| I8 | D3 DL/EBITDA | Caixa líquido = 0, empatado no melhor valor. EBITDA ≤ 0 com dívida → ausente (J4 elimina) | "Caixa líquido é o melhor valor" |
| I9 | J2b | Trava de compras. Vira eliminatório (venda) quando o relatório vigente tem ressalva e `pit.j2` marca `j2b_repetida` (os dois últimos DFP com ressalva) | Seção 4 |
| I10 | J7 e PL | Bancos: PL total/ativo < 5% ou lucro < 0. Seguradoras: só lucro < 0. PL total em J7, D3 e estresse; PL dos controladores em ROE, PL/MC e VCᵍ | J7 cita só bancos no índice de capital |
| I11 | Janelas | Até 8 exercícios (L−7..L; L−8 só para a média de capital). Fluxos só de exercícios de 11 a 13 meses. Desvio-padrão amostral | Seção 5.2 |
| I12 | Crescimento real | IPCA do mês de encerramento de cada exercício, se já divulgado em t. LPA normalizado: ((m₁/m₀)/(I_{L−1}/I_{L−4}))^{1/3} − 1 (inflação entre os centros das janelas) | "/IPCA" da tabela 5.3 |
| I13 | Deltas | ΔROIC = TTM − média dos 3 exercícios encerrados antes do período do TTM. Δmargem, ΔROE e retorno incremental: L contra L−3 | — |
| I14 | Ações por exercício | N conhecido no dia seguinte ao DT_RECEB do DFP, levado às unidades de t pelos desdobramentos e bonificações de ON e PN com data-ex no intervalo. Evento não reconciliado → métrica ausente | Comparabilidade sem olhar à frente |
| I15 | Emissão líquida | CAGR entre o N conhecido em t e o conhecido em t−3 anos (t−2 na falta), em unidades de t | A Petrobras só tem uma leitura do FRE (capital igual desde 2014); exigir duas leituras distintas a deixaria sem a métrica |
| I16 | D5 e V | Anos com proventos: L−4..L. Distribuição acima do caixa: L−2..L. Caixa após investimentos/MC: média de L−2..L (exige os 3). EV = MC + DL + PL de não controladores contábil; EV ≤ 0 → ausente | — |
| I17 | Normalização de 5 anos | Margem média e ROIC/ROE mediano dos exercícios L−4..L disponíveis, sem mínimo (o n fica na ficha) | Seção 6.3 não fixa mínimo |
| I18 | k ± 2 p.p. | Desloca k_e e k_d juntos | — |
| I19 | Trava: retornos | **Retorno total** (seção 7): fator (P_k·f + D)/P_{k−1}, com f o desdobramento e D os dividendos e JCP **comprovados** (valor bruto por ação, data-ex) reinvestidos. Proventos estimados não entram: a queda do preço fica sem ajuste e o passo é marcado. A mesma série vale para o β e o inverso da volatilidade.<br>• β: pares de pregões consecutivos com negócio, mínimo 120<br>• R₆₃: do último negócio até t−63 ao último até t<br>• sem negócio nos 10 últimos pregões, ε indefinido (não dispara)<br>`Config.trava_retorno_total=False` restaura a série só de preço | Ibovespa é índice de retorno total (coordenação, rc6). Nos demais sinais, proventos só do DFC |
| I20 | Trava: estado | Disparo só com a trava armada; ela se rearma quando ε > limiar. Na liberação, "nenhum sinal J" inclui J2b e J2c. Avaliada só em U_t. Reconstruída mês a mês de `trava_origem` = 31/05/2017 (insumo de sinal da janela reservada), de forma determinística. Para a amostra reservada, a origem tem de ser anterior | Sem a regra de rearme, a liberação seria anulada pelo mesmo resíduo no mês seguinte |
| I21 | Informação crítica | Balanço, lucro TTM, preço e MC. Mais um negócio no lote-padrão nos 21 pregões | O `Sim` tem uma só série de preço; aproxima "compra só no CODBDI 02" |
| I22 | Bloqueio de compras sem venda | Conjunto `j2b` do `Sim` = J2b, J2c (emenda, 1) e evento de quantidade não reconciliado na N | — |
| I23 | MC (emenda, 2) | `pit.mc(...)["identificacao"]`, padrão "proprio":<br>• **hipotese**: ordinária permitida; extra bloqueada (fora de `stress_ok` e MS = None, também na etapa 7)<br>• **nao_identificado**: V da compra = None, sem compras; a posição é mantida e os sinais continuam calculados | Emenda corrigida |
| I24 | Experimento 8 | Bloqueado ou inconclusivo → V da compra = −1 (< V mínimo): bloqueia só a ordinária. Etapa 7: MS inconclusivo vira 0 e μ = −∞ | Sem mudar `sim.py` (ver seção 5) |
| I25 | Uma empresa, uma posição | Com posição num instrumento, ele fica na lista (a troca da classe negociada não força venda). Sem posição, a classe negociada de U_t. Inverso da volatilidade: σ dos passos de log-preço; σ ausente → mediana | Seções 3.2 e 9.2 |
| I26 | Setor no `Sim` | A estratégia atualiza `sim.sector` com o setor PIT de cada posição e membro a cada fim de mês | Setor point-in-time nos limites |
| I27 | Grupos econômicos | Itaúsa 7617/Itaú 19348; Bradespar 18724/Vale 4170; Met. Gerdau 8656/Gerdau 3980; Cosan 19836/Rumo 17450/Compass 25127/Raízen 25917 e 23230; BB 1023/BB Seguridade 23159; Simpar 25003/Vamos 24716/Movida 23825 e 25828; Petrobras 9512/BR 24295 até 30/06/2019; Eletrobras 2437/Eletropar 15784 | Seção 8. JSL (22020) e Cosan Logística (23485) não entram: a tabela só cresce com fatos datados |
| I28 | TTM | `itr_comparativo` permitido e marcado. O TTM pode ser de período anterior ao balanço (marcado) | Seção 3.3 |

## 3. Contagens (média por fim de mês; disparos, liberações e MC são somas no ano)

Fonte: `tests_sinais/contagens_sinais.csv`, com 101 meses e `Config.completo()`. Totais no período:

- 17.056 empresas-mês no universo;
- 371 disparos da trava e 267 liberações;
- MC "hipotese" pela regra atual: 857 empresas-mês (o coordenador estima ~920);
- MC "nao_identificado" pela regra atual: 65 empresas-mês.

Hoje o `pit.mc` não traz `identificacao`, então o efeito aplicado é 0; os números acima são o diagnóstico `mc_ident_derivada`.

| Ano | U | Elim | J1 | J2a | J3 | J4 | J5 | J6 | J7 | J8 | J2b | P | Q base | Q completo | V | E | MS def. | MS ≥ μ | G | G em P | Disparos | Liberações | MC hip. | MC não id. | L todas | L40 | L20 |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| 2018 (7) | 132 | 51 | 3 | 0 | 27 | 20 | 34 | 18 | 0 | 1 | 2 | 81 | 80 | 73 | 81 | 37 | 46 | 5 | 24 | 4 | 21 | 10 | 28 | 0 | 39 | 39 | 20 |
| 2019 | 144 | 54 | 6 | 2 | 28 | 17 | 35 | 18 | 0 | 0 | 4 | 90 | 89 | 78 | 90 | 39 | 59 | 6 | 30 | 4 | 19 | 16 | 95 | 6 | 43 | 40 | 20 |
| 2020 | 159 | 67 | 7 | 4 | 26 | 20 | 49 | 16 | 0 | 1 | 4 | 92 | 91 | 84 | 92 | 42 | 61 | 12 | 52 | 10 | 67 | 39 | 103 | 4 | 45 | 40 | 20 |
| 2021 | 171 | 66 | 7 | 6 | 28 | 23 | 45 | 18 | 2 | 2 | 2 | 105 | 104 | 100 | 105 | 50 | 56 | 5 | 48 | 7 | 40 | 45 | 106 | 10 | 54 | 40 | 20 |
| 2022 | 184 | 72 | 5 | 4 | 31 | 17 | 48 | 23 | 2 | 1 | 2 | 112 | 112 | 105 | 112 | 53 | 60 | 7 | 60 | 10 | 73 | 33 | 107 | 11 | 57 | 40 | 20 |
| 2023 | 193 | 84 | 3 | 3 | 28 | 23 | 63 | 27 | 2 | 0 | 1 | 109 | 109 | 108 | 109 | 54 | 69 | 9 | 70 | 8 | 39 | 33 | 123 | 13 | 59 | 40 | 20 |
| 2024 | 186 | 77 | 2 | 2 | 26 | 17 | 61 | 18 | 1 | 0 | 0 | 110 | 109 | 109 | 110 | 55 | 67 | 10 | 63 | 7 | 26 | 24 | 112 | 7 | 57 | 39 | 20 |
| 2025 | 171 | 69 | 3 | 1 | 21 | 16 | 56 | 14 | 1 | 0 | 0 | 102 | 102 | 102 | 102 | 51 | 54 | 6 | 55 | 6 | 36 | 28 | 98 | 10 | 54 | 39 | 20 |
| 2026 (10) | 163 | 61 | 2 | 3 | 16 | 15 | 53 | 11 | 1 | 0 | 0 | 102 | 102 | 102 | 102 | 51 | 56 | 5 | 55 | 10 | 50 | 39 | 85 | 4 | 56 | 40 | 20 |

**Leitura:**

- J2b repetida foi 0 a 2 por mês. J2c, J9, J1 em financeiras e J7 ficaram próximos de zero.
- Os vizinhos de N ficam sempre no tamanho: L50 ≈ 39–50, L30 = 30, L25 = 25, L15 = 15. Com "todas", L passa de E por causa da permanência (0,40 ≤ Q < 0,50).
- E fica perto de |P|/2, porque Q é percentil em U_t e a entrada exige Q ≥ 0,50.

## 4. Ambiguidades e problemas dos dados

1. **J5 pela despesa financeira bruta (3.06.02):** medido na seção 7, com recomendação.
2. **N do FRE com a bonificação já contada** (Bradesco, 906). O FRE de 2016 repete o capital de 2015, anterior à bonificação de 10% de abr/2016, mas `pit` o marca `evento_ja_no_fre`. O N de meados de 2016 sai ~10% baixo, e a emissão líquida do Bradesco em 2019 fica em +3,2% a.a. Problema da camada PIT (heurística de `_estado`).
3. **Vale, 2019: PN = −59,4 mi no FRE.** A tesouraria foi atribuída à classe PN, e há só 12 golden shares. O MC usa só a ON sem descontar essa tesouraria (~1% alto). Camada PIT.
4. **Trava em empresas eliminadas.** Como a liberação exige "nenhum sinal J", os disparos em empresas com J ficam abertos (G ≈ 50–70; só 4 a 10 em P). Não afeta compras. Também ficam travadas, até o lucro voltar a 50% do da data do disparo, empresas cujo lucro do disparo era extraordinário (Eletrobras, desde nov/2019).
5. **"Hipotese" × ~920.** A regra derivada da `pit.mc` atual dá 857. A diferença deve estar nos casos que a nova regra trata como resíduo ou não identificado. Conferir quando a `pit.mc` nova chegar; o campo já é consumido.
6. **Mínimo de R$ 100 com muitas empresas.** No teste de fumaça (40 empresas, R$ 1.000/mês), os 2 primeiros meses não emitem ordem: a sobra é limitada a 1,5 w̃·W_lim ≈ R$ 37 por empresa. É mecânica da seção 9.4, não erro; afeta os primeiros meses de toda simulação com N grande.

## 5. Mudanças sugeridas em `qmodv3/sim.py` (não feitas)

1. **Série de compra separada.** Compra executada só com negócio no CODBDI 02, venda e avaliação com todos. Hoje: aproximação pela informação crítica (I21). `monta_mercado` já entrega `market.close_compra`.
2. **Campos explícitos `bloqueio_ordinaria` e `bloqueio_extra`.** Substituiriam o V = −1 do experimento 8 e a retirada de `stress_ok`/MS para "hipotese".
3. **Instrumento de compra distinto do mantido.** A seção 3.2 manda comprar a classe negociada mesmo com posição noutra classe da empresa, com limites somados por empresa. Hoje a estratégia compra o instrumento mantido.
4. **Etapa 7.** Sem a exigência de MS, o escore déficit × (1 + MS) precisa de um MS: hoje usa 0 quando é inconclusivo.

## 6. Testes (`tests_sinais/`)

| Arquivo | Resultado |
|---|---|
| `test_manual.py` (trava refeita com retorno total): 11 casos, 8 empresas, recalculados por SQL direto nas bases com a conta impressa:<br>• WEG: ROIC com o TTM refeito das partes; MC com o 2:1 de 2021; yields; taxas, WACC, VCᵍ, VC⁰ e MS; β, Blume e ε da trava<br>• Taesa: D3 e J4 regulado<br>• BB: ROE, PL/ativo, V, VCᵍ, MS e estresse<br>• Itaú: ROE e J7<br>• Vale: D4<br>• Gol: J1<br>• Petrobras: J3<br>• Klabin: J5 | 11/11 (todas as conferências iguais) |
| `test_casos.py`: borda e emenda:<br>• J2c bloqueia ordinária, bloqueia extra e não vende<br>• J2b repetida vende<br>• MC hipotese/nao_identificado/ausente<br>• experimento 8 só na ordinária; etapa 7<br>• essencial ausente; alternativa conta uma vez; cobertura 2 de 3<br>• recurso setor → macro → todas; financeiras entre si; grupo econômico; `configs_etapa`<br>• reais: unit (Taesa), banco (Itaú), PL negativo (Gol), recurso de setor, motivos de exclusão | 21/21 |
| `test_futuro_sinais.py`: 10 fins de mês × 2 empresas. Tudo depois de t perturbado numa cópia (a `perturba` de `tests_pit`), mais as linhas da extração do J5 de documentos recebidos em t ou depois. Comparados a ficha inteira (inclusive J5 nas 4 variantes e a trava de retorno total), percentis, dimensões, Q, V, C, E e as listas todas/40/20 | 20/20 iguais (`futuro20.log`) |
| `test_j5_manual.py`: J5 nas 4 variantes, 7 empresas × DFP 2020/2023, linhas escolhidas à mão e lidas do zip da CVM | 56/56 |
| `extrai_j5.py`, `construcao_j5.py`: extração auxiliar e medição das variantes (`j5_relatorio.txt`) | 3.06.02 extraído = base em 26.746/26.746 |
| `construcao.py` → `contagens_sinais.csv`: 101 fins de mês, só sinais | ~1 min |
| `test_fumaca.py`: a trava recusa um intervalo que cruza a amostra reservada; 3 meses de `monta_mercado` com fechamentos sintéticos; `Sim.run` com `estrategia(etapa1)`; ≤ 5 ordens/mês, nenhuma conta negativa | ok |

## 7. Emenda rc6: alternativas do J5 e trava de retorno total (só sinais)

### 7.1. Dados

A base `fundamentos.sqlite` **não tem** o que as variantes b, c e d precisam. A tabela `item` guarda só a linha mapeada (`desp_fin` = 3.06.02); não guarda as subcontas 3.06.02.xx, o resultado financeiro 3.06 nem as linhas de juros do DFC.

Para medir, `tests_sinais/extrai_j5.py` lê os zips abertos da CVM (`/mnt/user-data/uploads/…/cvm`, DFP e ITR de 2016 a 2026, DRE e DFC MI/MD, consolidado e individual). Grava `tests_sinais/j5_variantes.sqlite` (90.141 documento-colunas) **fora de `base/` e de `pipeline/`**.

- O 3.06.02 extraído confere com a base em 26.746 de 26.746 documentos.
- `Sinais` lê essa extração por `FonteJ5`. Só usa documentos que `pit.documentos(cd, t)` já devolve (dt_receb < t), na mesma versão e na base do TTM, e refaz o TTM com as mesmas partes (DFP, ou acumulado + exercício anterior − acumulado do ano anterior; na falta deste, a coluna comparativa, marcada).

**Para produção,** `pipeline/cvm.py` precisa gravar em `item`/`ttm` o resultado financeiro (linha de 2º nível "resultado financeiro") e, se escolhida a variante c, os juros pagos (regra abaixo). `pit.ttm` passa a devolvê-los.

### 7.2. Variantes (`Config.j5_base`) e regras

| Variante | Denominador | Regra |
|---|---|---|
| a | \|3.06.02\| | Regra atual |
| b | \|3.06.02 − linhas de câmbio/derivativos\| | Linhas mais altas sob 3.06.02 com "cambi", "derivativ", "hedge" ou "swap", sem "monetár"/"juro"/"encargo". Linha mista sem filhas fica (marcada); sem subcontas, usa o total |
| c | Juros pagos (DFC) | Linhas mais altas em 6.01/6.03 com "pago(s)"/"pagamento(s)" ou "amortização de juros", e "juro" (ou "encargos financeiros", ou "encargo" de empréstimo/financiamento/debênture). Excluídas, e marcadas:<br>• "a pagar", "não pagos", provisão, salários, pagamento baseado em ações, JCP/dividendos/recebidos<br>• linhas que misturam principal<br>• arrendamento sem empréstimo<br>• valores positivos<br>Sem nenhuma linha nas partes do TTM, não calculável |
| d | \|3.06\| quando negativo | Resultado financeiro ≥ 0: J5 não se aplica |

- **Fallback** (`j5_fallback`): uma variante não calculável usa a), marcada. Com `"nenhum"`, o J5 fica não avaliável.
- A cobertura da D3 usa o mesmo denominador do J5.

### 7.3. Medição (`construcao_j5.py`, `j5_relatorio.txt`; 101 fins de mês, `Config.completo(j5_base=v)`)

**Eliminações pelo J5 por mês (média do ano), e quantas usaram o fallback para a):**

| Ano | a | b | c | d | Fallback c |
|---|---:|---:|---:|---:|---:|
| 2018 | 34,0 | 32,9 | 19,6 | 23,1 | 17,1 |
| 2019 | 34,7 | 32,4 | 18,9 | 20,1 | 19,3 |
| 2020 | 49,0 | 46,4 | 25,9 | 27,4 | 19,8 |
| 2021 | 44,7 | 42,1 | 27,1 | 26,6 | 20,8 |
| 2022 | 48,2 | 47,8 | 25,7 | 28,2 | 19,2 |
| 2023 | 63,4 | 62,3 | 37,2 | 34,8 | 18,3 |
| 2024 | 61,2 | 60,5 | 35,4 | 36,2 | 16,5 |
| 2025 | 55,8 | 54,2 | 26,2 | 26,9 | 14,2 |
| 2026 | 52,6 | 50,8 | 23,5 | 25,4 | 10,7 |

**Cobertura** (5.313 empresas-trimestre não financeiras de U_t):

- b: calculável em 100%, mas só **13,6%** têm câmbio ou derivativo identificado nas subcontas. **72,4%** não têm subcontas e ficam iguais a a); 249 têm linha mista.
- c: calculável em **88,6%**:
  - 603 sem linha de juros pagos (fallback);
  - 216 com a linha só em parte dos trimestres;
  - 139 com juros pagos no TTM ≤ 0.
- d: calculável em 100%; não se aplica (resultado financeiro ≥ 0) em 19,4%.

**Falham em a) e não na variante** (top 15 por empresas-mês, em `j5_relatorio.txt`):

- b (200 empresas-mês): Rumo, Eletrobras/Axia, Cosan Log., Azzas, Raízen, Gol, Cosan…
- c (2.602): Yduqs, LWSA, Rumo, Rede D'Or, Schulz, BrasilAgro, Klabin (50), Anima, Suzano (47), Marcopolo, Brava, Axia, SulAmérica, Prio Forte, Hidrovias.
- d (2.446): BrasilAgro, Rede D'Or, Schulz, Yduqs, SulAmérica, Prio, Méliuz, Americanas, Marcopolo, Randon, Frasle, Axia, LWSA, BR Partners, Positivo.

**Falham na variante e não em a):**

- b (39): Energisa (19), Cosan, Rumo, Azul, Alpargatas, Klabin.
- c (283):
  - GPA, Casas Bahia, Alliança, IMC, Usiminas;
  - Helbor, Even, Mitre e JHSF: juros capitalizados no estoque são pagos mas não lançados como despesa;
  - Localiza, Porto Seguro, Ultrapar, Três Tentos.
- d (217): Casas Bahia, GPA, Alliança, IMC, Usiminas, Embraer, Klabin.

**Falha estrutural de a), b) também:** 142 empresas-trimestre (8 empresas: Via/Casas Bahia, GPA, IMC, Alliança, Usiminas…) têm 3.06.02 = 0 no ITR. Elas informam o resultado financeiro só líquido, em 3.06, e o J5 nunca dispara para elas; em 129 desses trimestres o resultado líquido é negativo. Klabin faz o mesmo nos ITR de 2020. Outros 40 trimestres têm 3.06.02 positivo.

**E e listas** (média mensal; sobreposição = |X∩A|/|A|):

| Variante | J5 | Eliminadas (total) | E | E∩A | L todas | ∩A | L40 | ∩A | L20 | ∩A |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| a | 50,0 | 67,8 | 48,5 | 1 | 52,0 | 1 | 39,5 | 1 | 19,9 | 1 |
| b | 48,4 | 66,8 | 49,0 | 0,983 | 52,3 | 0,985 | 39,5 | 0,973 | 19,9 | 0,944 |
| c | 27,0 | 51,9 | 55,9 | 0,972 | 59,0 | 0,971 | 39,7 | 0,887 | 20,0 | 0,871 |
| d | 27,9 | 52,4 | 55,4 | 0,972 | 59,0 | 0,975 | 39,8 | 0,893 | 20,0 | 0,856 |

### 7.4. Conferência à mão (`test_j5_manual.py`)

7 empresas × DFP 2020 e 2023, com as linhas escolhidas à mão pela descrição e o valor lido do zip: 56 conferências, todas iguais. Cobertura EBIT/denominador (\* = J5 elimina):

| Empresa | Ano | EBIT (R$ mi) | a | b | c | d |
|---|---|---:|---:|---:|---:|---:|
| Klabin | 2020 | 3.215 | 0,40\* | 0,40\* | 2,21 | 0,46\* |
| Suzano | 2020 | 8.443 | 0,32\* | 0,32\* | 2,33 | 0,32\* |
| JBS | 2020 | 20.503 | 1,30 | 1,30 | 5,85 | 1,68 |
| Petrobras | 2020 | 49.621 | 0,95\* | 0,95\* | 3,14 | 1,00 |
| Vale | 2020 | 52.068 | 2,00 | 2,00 | 13,31 | 2,16 |
| Embraer | 2020 | −1.681 | −1,45\* | −1,45\* | — (não calculável) | −1,03\* |
| Gerdau | 2020 | 5.194 | 2,74 | 3,08 | 4,81 | 3,06 |
| Klabin | 2023 | 4.249 | 4,14 | 4,14 | 2,25 | 9,76 |
| Suzano | 2023 | 12.216 | 2,62 | 2,62 | 2,58 | n/a (resultado +) |
| JBS | 2023 | 5.350 | 0,55\* | 0,55\* | 0,83\* | 0,79\* |
| Petrobras | 2023 | 189.342 | 8,35 | 8,35 | 19,13 | 15,96 |
| Vale | 2023 | 65.272 | 5,50 | 5,50 | 17,66 | 6,72 |
| Embraer | 2023 | 1.523 | 0,87\* | 0,87\* | 1,77 | 1,58 |
| Gerdau | 2023 | 10.453 | 4,62 | 7,40 | 12,18 | 9,45 |

O que as subcontas mostram nesses casos:

- Petrobras põe câmbio e variação monetária numa linha só (mista), então b) = a).
- Vale tem subcontas zeradas.
- Klabin, Suzano e JBS não têm subcontas.
- Gerdau é a única com câmbio separado.

### 7.5. Recomendação para a rc6: variante d (resultado financeiro líquido, 3.06)

1. **Cobertura e uniformidade.** É um campo estruturado, presente em 100% dos trimestres e com a mesma definição para todas as empresas. Fecha a falha de a) e b), que deixam passar quem informa só o líquido (142 trimestres).
2. **b) não resolve.** Em 72% dos trimestres não há subcontas, e a mudança depende de como cada empresa abre a DRE, não da economia. Para Klabin, Suzano e JBS, b) = a).
3. **c) é o conceito mais próximo de "cobertura de juros", mas exige classificação de texto.** Isso pede uma leitura cega, como o J2, antes de congelar. Ainda assim:
   - falta em 11,4% dos trimestres, e o fallback mistura critérios;
   - pune incorporadoras e locadoras pelos juros capitalizados ou ligados à frota.
4. **d) é coerente com o J4**, que usa dívida líquida: o ônus financeiro líquido do caixa.

**Custo assumido:** d) mantém a perda cambial **líquida**. Klabin e Suzano em 2020 continuam eliminadas (0,46 e 0,32), porque a perda de 2020 foi real no resultado. Se o objetivo for tirar todo o câmbio, só c) faz isso, com os custos acima. c) pode ser relatada como sensibilidade.

### 7.6. Trava de retorno total

Disparos e liberações (somas no ano) e travadas por mês (médias), série só de preço → retorno total:

| Ano | Disparos | Liberações | G | G em P | G em E |
|---|---|---|---|---|---|
| 2018 | 21 → 19 | 10 → 11 | 24 → 24 | 4,0 → 4,3 | 2,0 → 2,3 |
| 2019 | 19 → 17 | 16 → 14 | 30 → 28 | 3,6 → 3,2 | 1,5 → 1,2 |
| 2020 | 67 → 66 | 39 → 37 | 52 → 52 | 10,5 → 10,4 | 3,7 → 3,6 |
| 2021 | 40 → 36 | 45 → 43 | 48 → 47 | 7,1 → 6,2 | 1,9 → 1,6 |
| 2022 | 73 → 67 | 33 → 28 | 60 → 57 | 10,4 → 9,2 | 3,6 → 2,5 |
| 2023 | 39 → 35 | 33 → 30 | 70 → 69 | 7,5 → 6,9 | 1,4 → 1,2 |
| 2024 | 26 → 23 | 24 → 21 | 63 → 62 | 6,8 → 6,2 | 1,4 → 1,2 |
| 2025 | 36 → 33 | 28 → 26 | 55 → 53 | 6,2 → 5,4 | 2,2 → 1,6 |
| 2026 | 50 → 43 | 39 → 33 | 55 → 53 | 9,7 → 7,9 | 5,5 → 4,0 |
| **Total** | **371 → 339** | **267 → 243** | | | |

- Com retorno total, os disparos caem 9%: a queda do preço na data-ex deixa de contar como queda residual.
- 736 de 17.056 empresas-mês (4,3%) têm provento **estimado** na janela de 63 pregões, sem ajuste e marcado. São 7,4% em 2018 e 0,1% em 2026, acompanhando a cobertura da brapi.

O caso da WEG em `test_manual.py` foi refeito com retorno total (JCP de R$ 0,02053 em 28/06/2021 reinvestido).

## 8. J5 no pipeline registrado: fonte, regras e cobertura

A partir daqui, b, c e d não dependem mais da extração auxiliar `tests_sinais/j5_variantes.sqlite` (removida).

### 8.1. Fonte

`pipeline/cvm_financeiro.py` (só biblioteca padrão, um comando, idempotente) grava `base/financeiro.sqlite` a partir dos mesmos zips de `cvm.py`: DFP 2010–2026 e ITR 2011–2026, índice, DRE e DFC MI/MD, consolidado e individual. Não altera `cvm.py` nem `fundamentos.sqlite`.

**Tabelas:**

- `documento`: 228.965 linhas. Uma por documento, versão, base, coluna (ÚLTIMO/PENÚLTIMO) e período (acumulado/trimestre), com `dt_receb` e `id_doc` do índice e as linhas:
  - 3.06 (rf);
  - 3.06.01 (rec_fin);
  - 3.06.02 (desp_fin);
  - câmbio retirado (fx), n_sub, misto;
  - juros pagos (jp, n_jp);
  - `tem_dre`, `tem_dfc`.
- `subconta`: 114.906 linhas sob a despesa financeira, com descrição, nível, classe e se foi retirada.
- `juros_linha`: 105.321 linhas de DFC examinadas, com descrição, valor, regra e uso.
- `meta`: geração, entradas, regras e a conferência.

**Conferência** (impressa e gravada em `meta`):

- 3.06.02 = `fundamentos.item` desp_fin acumulado em **39.668/39.668** documentos, e **26.746/26.746** nos comerciais de 2016 em diante;
- `dt_receb` igual ao de `fundamentos` em 42.210/42.213. Os 3 diferentes são os casos de versão do relatório de fundamentos, seção 2.

### 8.2. Acesso PIT

`financeiro_ttm(cd, t, item, ancora="ebit", permite_comparativo=True)`, com item ∈ {rf, rec_fin, desp_fin, fx, jp}. Segue **exatamente** o `pit.ttm`:

- toma o TTM do EBIT em t: período, documento, base, método e o campo `partes` da linha de `fundamentos.ttm`;
- soma as mesmas partes: DFP; ou acumulado + exercício anterior − acumulado do ano anterior;
- no `itr_comparativo`, a coluna PENÚLTIMO do próprio ITR; a parte FY na base individual quando o TTM a lê assim;
- disponibilidade: dt_disp < t, logo todas as partes com dt_receb < t.

Devolve o valor e as partes (com n_jp, n_sub, misto e tem_dfc).

**Entrega:** `pipeline/pit_financeiro.patch` anexa o bloco de `pipeline/pit_financeiro.py` ao fim do `pit.py` da rc6, sem mudar nenhuma linha existente. Foi aplicado depois da bateria da coordenação; as 1.450 linhas originais ficaram idênticas. SHA-256 antes: `2ed272ce…`; depois: `833c3b73…`. `Sinais` usa o método da classe e, só se ele faltar, instala o mesmo código.

**Testes:** `tests_pit/test_futuro_financeiro.py`:

- coerência: `financeiro_ttm(desp_fin)` = `pit.ttm` desp_fin em todas as não financeiras de U_t em 12 fins de mês;
- invariância ao futuro em 10 datas, com as 5 bases mais `financeiro.sqlite` perturbadas depois de t.

### 8.3. Regras (as da seção 7.2, agora no pipeline)

- **d)** J5 = EBIT/\|rf\| quando o resultado financeiro dos 12 meses (3.06, linha de 2º nível "resultado financeiro") é negativo. Se ≥ 0, não se aplica (não elimina).
- **c)** J5 = EBIT/juros pagos.
  - Entram: linhas mais altas de 6.01/6.03 com "pago(s)"/"pagamento(s)" ou "amortização de juros", e "juro" (ou "encargos financeiros", ou "encargo" de empréstimo/financiamento/debênture).
  - Excluídas e marcadas em `juros_linha.regra`:
    - "a pagar", "não pagos", provisão, salários, férias, pagamento baseado em ações, atraso, apropriação, JCP/dividendos/recebidos;
    - `misto_principal`, `arrendamento`, `positivo_excluido`.
  - Sem nenhuma linha nas partes do TTM, não calculável: fallback para a), marcado.
- **Padrão:** `Config.j5_base = "d"`. O denominador do J5 também é o da cobertura da D3.

### 8.4. Cobertura e contagens

5.313 empresas-trimestre não financeiras de U_t (jun/2018–out/2026):

- d) calculável em 100%; não se aplica em 1.030 (19,4%);
- c) calculável em 88,7%:
  - 603 sem linha de juros pagos;
  - 215 com a linha só em parte dos trimestres;
  - 140 com juros pagos no TTM ≤ 0;
- b) calculável em 100%, com câmbio retirado em 13,6% e sem subcontas em 72,4%.

As eliminações por mês pelo J5 (média do ano) são **iguais às da seção 7.3** em todas as variantes e anos, à primeira casa decimal. As únicas diferenças:

- o fallback de c) em 2018 (17,1 → 17,0);
- 33 trimestres, em vez de 18, marcados `comparativo`: agora as partes são exatamente as do `pit.ttm`.

As sobreposições de E e das listas mudaram também em a), que não usa a fonte nova: o efeito vem do `pit.py` da rc6 (identificação do MC, N), não do J5. Detalhe em `tests_sinais/j5_relatorio.txt`; a versão anterior está em `j5_relatorio_extracao_aux.txt`.
