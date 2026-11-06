# Documentação dos 53 eventos societários sem razão documentada

Arquivo de dados: `documentos_eventos.csv` (53 linhas, uma por evento de entrada, sem desdobramento por classe porque as classes sempre tiveram a mesma razão).

## Limites desta coleta

- O RAD da CVM não foi usado. A tentativa de abrir um documento do RAD foi bloqueada (robots.txt no WebFetch, 403 do proxy no curl, e a ferramenta de raspagem recusou a chamada por classificá-la como contorno de bloqueio; não foi repetida).
- Os avisos oficiais finais ficaram, em geral, inacessíveis. Quando não havia cópia do documento no site de RI ou na B3, a fonte é notícia que cita o aviso (confiança média).
- As linhas `tipo_fonte = b3` com URL `sistemaswebb3-listados.b3.com.br` (ENGI, DEXP, AXIA) vêm da página de proventos da B3 lida por um provedor de dados. Nela o campo `factor` da BONIFICACAO é percentual (10 = 10%), e `last_date_prior` é a data-com.
- Os créditos do Firecrawl acabaram durante o trabalho (a consulta de proventos B3 para SLCE, KLBN, POMO, ALUP e UNIP não rodou). Isso limitou a verificação das datas com/ex em alguns casos.
- Tickers e ISINs dos ativos recebidos (AMER3, XPBR31, AMOB3, ATED3, RRRP3, VSTE3, ARND3) vêm do arquivo de preços, não de documento.
- A citação das linhas ITSA (Fato Relevante) e NATU3 (comunicado de imprensa) está em inglês, pois só a versão em inglês foi lida.

## Contagens

| Tipo | Eventos |
|---|---|
| bonificacao | 16 |
| sem_evento | 10 |
| grupamento | 9 |
| desdobramento | 7 |
| cisao_em_acoes | 6 |
| incorporacao | 2 |
| reducao_capital_dinheiro | 1 |
| troca_codigo | 1 |
| nao_encontrado | 1 |
| dividendo_extraordinario | 0 |

| Confiança | Eventos |
|---|---|
| alta (documento oficial: B3, RI) | 16 |
| média (notícia citando o aviso) | 25 |
| baixa (indireto ou sem documento) | 12 |

Cruzamento: das 16 de alta, 12 são bonificações (ENGI, DEXP, AXIA, ITSA, POMO, SLCE, KLBN, ALUP 2024), mais IRBR3, TIMS3, TOKY3 (20:1) e NATU3.

## Eventos que não são ação societária (sem_evento)

- **Lacuna de negociação em papel ilíquido (8):** MRSA6B, MRSA5B, CPLE5 (2020 e 2021), PINE3, SHUL3 (2021 e 2022). Todos com marcador vazio e negócios de 100 a 2.400 ações. Classificação por exclusão (confiança baixa), sem documento que prove ausência. Obs.: o `cd_cvm` 23272 dado para MRSA aponta para outra empresa (LOG CP) no índice IPE.
- **SHUL3 (14135):** a data 12/09/2022 é só o primeiro negócio após lacuna. O evento real documentado é a bonificação de 100% (fator 2,0) com data-ex em 14/04/2022 (DividendoBR reproduz o aviso de 13/04/2022). Para o backtest, aplicar na data 14/04/2022, não na da lacuna.
- **VULC3 (16377):** dividendos intercalares de R$ 86 milhões, data-com 03/11/2021 (Money Times). Dividendo ordinário, sem fator de quantidade; valor por ação não informado.
- **LLIS3 (10515):** data de FRE (14/12/2022) é o anúncio, não a mudança de quantidade; o grupamento 8:1 está no id 10517 (09/02/2023).
- **BLUT3 (2732):** duplicata de 2731 com data deslocada em um dia; não há salto de preço em 06/09/2022.

Não localizado (`nao_encontrado`): TOKY3 05/06/2026 (15253). O único grupamento documentado da Toky é o 20:1 efetivado em 28/08/2026; o marcador EG dura só 12 pregões e o preço volta a 0,32 em 17/06.

## Divergências com a razão de preço acima de 15%

| id | Ticker | Esperado | Observado | Desvio | Leitura |
|---|---|---|---|---|---|
| 13158 | REAG3 | 1,000 | 1,423 | +42,3% | Troca de código sem relação; pico de mercado no primeiro dia (1,58), revertido no seguinte. Não é erro de fator. |
| 3524 | BRPR3 | 0,530 (só dinheiro R$ 110) | 0,272 | -48,6% | Restituição em dinheiro mais cotas do fundo BRPR Corporate Offices (R$ 1,23 bi, sem ticker). Contando as cotas (~R$ 105,9 por ação, derivado) o esperado seria 0,078. Documentado apenas por notícia; **não aplicar de forma automática**. |
| 8713 | IRBR3 | 30,0 | 23,72 | -20,9% | Fator 30:1 confirmado por aviso do RI (alta). A InfoMoney reporta queda de 20,93% na primeira sessão pós-grupamento: movimento de mercado. |
| 1803 | BBRK3 | 10,0 | 12,4 | +24,0% | Grupamento 10:1 confirmado só pela proposta de 17/07/2018 (notícia). O preço subiu 24% além do teórico (0,30 -> 3,72). |
| 9811 | JBDU4 | 0,250 | 0,289 | +15,6% | Redação "três ações novas por uma" é ambígua (fator 3 ou 4); a leitura 4 coincide com o FRE do arquivo de entrada, que não foi buscado. Confiança baixa. |
| 11437 | NATU3 | n/a | 0,276 | n/a | A razão do arquivo é artefato (compara 2019 com 2025, reuso do ticker/ISIN). Paridade 1:1 com NTCO3 confere (-5,6%). |

Desvios entre 5% e 15%: POMO3 (-6,0%, com JCP), LAME3/LAME4 (-6,6% e -8,8%, usando BTOW3 a R$ 68 antes do ex), LLIS3 (-6,6%), NGRD3 (+7,8%), BRPR3 2º (+7,5%), TRAD3 (+9,3%). Os demais ficam abaixo de 5%.

## Discrepâncias de datas e de entrada

- **UNIP5 (15816):** a data-ex real é 19/04/2024 (data de corte 18/04); a B3 só registra 22/04 por ser o primeiro negócio do papel ilíquido.
- **POMO3/4:** o documento diz bonificação de 20% (duas novas para cada dez), embora manchetes falem em 10%.
- **BIDI3/4/11:** o fator 22,66 do FRE no arquivo de entrada não confere com o aviso (desdobramento 1->3).
- **ENAT3:** relação de troca da notícia (0,809225 RRRP3 por ENAT3) difere da relação 0,805013 do arquivo de entrada (brapi). Sem documento oficial para decidir.
- **ATOM3 (758):** aviso de 19/11/2024 dava ex-cisão em 13/12; o de 03/12/2024 corrigiu para 11/12/2024, que bate com a B3.
- **ITUB3/4:** não é dividendo (marcador ED) e sim cisão parcial de XPart com BDRs de XP (1 BDR por 43,3128 ações).
- **TIMS3 e NGRD3:** operações compostas (grupamento seguido de desdobramento). TIMS3: fator líquido 1,0; NGRD3: 100:1 e depois 1:4, fator líquido 0,04.

## Eventos que não foi possível documentar

- **Sem proporção localizada:** BLUT3 (2731; grupamento aprovado em 03/08/2022 segundo o índice IPE), ATOM3 756 (bonificação de 2022 segundo o índice IPE) e ATOM3 758 (relação de entrega de ações da Atom Educação, ATED3, não divulgada nos PDFs lidos).
- **Sem data-com ou sem data-ex em fonte buscada:** BBRK3, BPAC5, SLCE3, KLBN11, TRAD3 (data-com), LLIS3 (data efetiva), JBDU4, BRPR3 (3524, data-com), ATOM3 758 (data-com), REAG3 (data-com) e ENAT3 (ex derivada do último pregão).
- **Documentados só por exclusão (sem documento):** MRSA6B, MRSA5B, CPLE5 x2, PINE3, SHUL3 2021.
- **Não encontrado:** TOKY3 05/06/2026.
