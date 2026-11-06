# Documentação de eventos corporativos – lista 2 (30 eventos)

Arquivo: `documentos_eventos_2.csv` (mesmo esquema de `documentos_eventos.csv`). Fontes: WebSearch + WebFetch; RAD/CVM não acessado; Firecrawl não usado. O WebFetch devolve extratos resumidos: as citações são os trechos que ele retornou entre aspas, mas alguns textos vêm só em paráfrase (indicado em `nota`). ISINs de ASAI3, ATED3, AZTE3 e AZUL3 vêm do `precos.sqlite`, não de documento.

## Contagem
| tipo | n |
|---|---|
| grupamento | 13 |
| bonificação | 6 |
| cisão em ações | 4 |
| desdobramento | 3 |
| troca de código | 2 |
| sem evento (efeito líquido 1:1) | 1 |
| dividendo extraordinário | 1 |

Confiança: alta 7 (documento oficial: B3, RI, FR/IPE), média 17 (notícia que cita o ato), baixa 6.

## Grupo 1 (fator brapi × preço)
Fatores confirmados, em todos os casos o desvio de preço vem de arredondamento de centavos ou de movimento de mercado:
- **AMER3 2024-08-27**: 100:1 (4 notícias + IPE). Fechamento anterior R$ 0,05; imprensa relata salto de +40,6% na data ex. **Grande movimento de mercado: sim.**
- **PDGR3 2023-03-06**: 100:1 (AGE 23/01/2023). Surpresa: a AGE de 22/11/2022 propunha 40:1.
- **PDGR3 2025-02-28**: 125:1 (aviso da companhia + edital B3). O 10:1 aprovado em jul/2024 nunca foi executado.
- **PDGR3 2025-11-17**: 200:1 (edital B3 + 2 notícias). Notícias dizem “14/11”, o arquivo B3 só agrupa em 17/11.
- **AMBP3 2025-08-05**: desdobramento 1:10 (2 notícias + FR). Alta de ~19% no dia. **Movimento de mercado: sim.**
- **RCSL4 2026-03-03**: desdobramento 1:4. Papel muito volátil (+23% sobre o teórico). Falta data-ex em texto.
- **JFEN3 2026-09-18**: 5:1, mas **só uma notícia traz a razão** (IPE confirma AGE e FR, sem razão). Preço do dia ex (2.300 papéis) 32% abaixo do teórico, converge depois.

## Grupo 2 (CIS RED CAP)
- **PCAR3 2021-03-01**: cisão da Sendas Distribuidora, **1 ASAI3 por 1 PCAR3** (Money Times 31/12/2020). Nenhum texto menciona redução de capital.
- **AZEV3/AZEV4 2025-02-14**: entregue **AZTE3** (ISIN BRAZTEACNOR4), 1 ON AZTE por ação ON ou PN AZEV, conforme o FR de 27/09/2024 (o próprio FR admite ajuste prévio). Aviso final de 11/02/2025 não lido; OC 006/2025 da B3 confirma a data 14/02/2025.

## Grupo 3
Encontrados: KEPL3 (3:1, ex 06/05/2022), ROMI3 (10%), ALUP11 (4%), KLBN3/4 (10%, edital B3), SEQL3 (20:1), RCSL3 (2:1), LIGT3 (inplit líquido 1:1), SYNE3 (dividendo R$ 8,1890/ação), AZUL53 2026-04-20 (150.000:1, FR da Azul), TOKY3 2026-06-05 (**4:1**), BLUT3 (4:1, fonte agregadora).

Surpresas:
- **TOKY3 2026-06-05** não era “sem evento”: grupamento 4:1 aprovado em 30/04/2026, efetivo em 03/06 (04/06 foi feriado). Corrige o `nao_encontrado` anterior (id 15253).
- **JSLG3 2020-11-11** não é split: é JSLG11→JSLG3 da nova JSL; o mesmo ISIN guarda a JSL antiga (virou SIMH3 1:1) até 17/09/2020. Não encadear retornos pela lacuna.
- **GOLL4→GOLL54**: não é grupamento nem nova classe; é mudança de código/ISIN e fator de cotação 1.000 na saída do Chapter 11, com diluição de ~99,8% (estimativa do BTG).
- **SYNE3**: o preço caiu 20% mais que o dividendo; sem explicação em fonte.
- **LIGT3**: grupamento 100:1 com desdobramento 1:100 simultâneo (efeito líquido nulo).
- **AZUL53 2026-02-19**: grupamento 75:1 só documentado como proposta/aprovação em AGE de 12/02; data efetiva não documentada.
- Evento extra fora da lista: conversão PN→ON da Azul (75 ON por PN) em 15/01/2026.

## O que segue sem documento
- **SHUL4 2021-04-16** (bonificação; razão não achada — não usar os 100% de 2022).
- **ATOM3 2022-05-02** (bonificação; razão não achada).
- **ATOM3 2024-12-11** (cisão com entrega de ATED3; relação não divulgada nos avisos).
- **JFEN3 2023-02-22** (5:1 só inferido pela contagem de ações: 105.203.815 → 21.040.763).
- **RCSL4 2023-07-10** (2:1 presumido; notícia cita só RCSL3).
- **AZUL53 2026-02-19** e **BLUT3** (confiança baixa, fonte única/ausente de aviso final).
