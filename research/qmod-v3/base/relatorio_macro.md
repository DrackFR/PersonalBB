# Relatorio da base macro (backtest pre-registrado)

Gerado por `pipeline/macro.py` (deterministico). DB: `base/macro.sqlite`.

**Periodo selado: 2012-07-01 a 2018-05-31.** Neste relatorio so ha contagens de cobertura/qualidade para essa janela; nenhum retorno, nivel medio de taxa ou estatistica de desempenho foi calculado ou e reportado para ela (outliers e spreads dentro da janela aparecem apenas como contagem ou omitidos).

## 1. Resumo de cobertura

| tabela | linhas | inicio | fim |
|---|---|---|---|
| cdi | 4731 | 2008-01-02 | 2026-10-30 |
| ipca | 387 | 1994-07 | 2026-09 |
| ibov | 7428 | 1996-11-05 | 2026-10-30 |
| idiv | 3679 | 2012-01-02 | 2026-10-30 |
| nefin | 6367 | 2001-01-02 | 2026-09-08 |
| tesouro_10a | 5450 | 2004-12-31 | 2026-10-30 |
| tesouro_titulos | 178072 | 2004-12-31 | 2026-10-30 |

Ultima sessao do Ibovespa na base: 2026-10-30. Defasagem do fim de cada serie diaria: CDI 2026-10-30, IDIV 2026-10-30, NEFIN 2026-09-08, Tesouro 2026-10-30.

## 2. CDI

- Fonte: BCB SGS 12 (% ao dia, virgula decimal) em dois arquivos; convertido para fracao (valor/100). A taxa do dia d vale de d ate a proxima sessao.
- Linhas: arquivo 2008-2017 = 2513, arquivo 2018-2026 = 2218; total unico = 4731.
- Fronteira dos arquivos: ultimo dia do 1o = 2017-12-29 (0.026444 %), primeiro do 2o = 2018-01-02 (0.026444 %); sem sobreposicao de datas: sim; datas duplicadas: 0; conflitos de valor: 0.
- Valores nao positivos: 0.
- Contra as sessoes do Ibovespa (2008-01-02 a 2026-10-30): 0 sessoes sem CDI; 63 datas de CDI sem sessao do Ibovespa.
  - CDI em dias sem pregao por ano: 2008:5, 2009:4, 2010:4, 2011:2, 2012:7, 2013:5, 2014:5, 2015:4, 2016:2, 2017:2, 2018:5, 2019:5, 2020:3, 2021:4, 2022:1, 2023:1, 2024:2, 2025:2 (feriados da B3 com dia util bancario; esperado)
- Saltos diarios > 1.0 p.p. anualizados (base 252): fora da janela 9 -> 2009-03-12 (-1.48 p.p.), 2021-08-05 (+1.00 p.p.), 2021-09-23 (+1.00 p.p.), 2021-10-28 (+1.50 p.p.), 2021-12-09 (+1.50 p.p.), 2022-02-03 (+1.50 p.p.), 2022-05-05 (+1.00 p.p.), 2024-12-12 (+1.00 p.p.), 2025-03-20 (+1.00 p.p.); dentro da janela (so contagem): 2.

**CDI do arquivo vs `macro_obs` SGS:12 do terminal** (SGS:12 so existe de 2015-11-03 a 2026-10-30, 2760 obs.):
- Datas em comum: 2760; divergencias (|dif| > 1e-9 % a.d.): 0 no total (0 fora da janela, 0 dentro da janela); maior |dif| fora da janela: 0.
- Datas so em SGS:12 (nao no arquivo): 0; datas so no arquivo dentro do intervalo do SGS:12: 0.

## 3. IPCA (SIDRA 1737, numero-indice)

- 387 meses, 1994-07 a 2026-09 (apenas a partir de 1994-07, Plano Real; antes disso o indice esta em moedas antigas e foi descartado). Meses faltantes no intervalo: 0.
- **Regra de disponibilidade (`disponivel_em`)**: o IBGE nao divulga o IPCA num dia fixo (em geral entre os dias 6 e 16 do mes seguinte; o calendario oficial nao esta nas fontes locais e nao foi consultado). Regra conservadora adotada: dia 15 do mes seguinte ao de referencia; se cair em sabado/domingo, passa para a segunda-feira seguinte (feriados nacionais nao tratados; o atraso so aumenta a cautela). O modelo so deve usar o indice do mes M em datas >= `disponivel_em`. Ex.: ref. 2026-09 -> 2026-10-15; ref. 2026-12 -> 2027-01-15.
- Risco residual: se algum mes tiver sido divulgado depois do dia 15 (ex.: greves/atrasos do IBGE), a regra pode ser otimista nesse mes. Nao verificado.
- Numero-indice nao e revisado pelo IBGE; mas o valor do terminal e um snapshot de 2026-11 (sem historico de vintages).
- Variacoes mensais atipicas (|var| > 2% ou queda < -0,5%, a partir de 1996) fora de 2012-07..2018-05: 5 -> 1998-08 (-0.51%), 2002-11 (+3.02%), 2002-12 (+2.10%), 2003-01 (+2.25%), 2022-07 (-0.68%); dentro dessa janela (so contagem): 0.

## 4. Ibovespa e IDIV

- Ibovespa (`^BVSP`, fonte unica brapi, fechamento): 7428 sessoes, 1996-11-05 a 2026-10-30; duplicatas por data: 0; nulos/nao positivos: 0 (filtrados na leitura). Serve de calendario de referencia.
- Saltos diarios do Ibovespa |var| > 12%: fora da janela 12 -> 1997-10-27 (-14.97%), 1998-09-10 (-15.81%), 1998-09-11 (+13.38%), 1998-09-15 (+18.68%), 1999-01-15 (+33.42%), 2008-10-13 (+14.66%), 2008-10-28 (+13.43%), 2020-03-09 (-12.17%), 2020-03-12 (-14.78%), 2020-03-13 (+13.91%), 2020-03-16 (-13.92%), 2026-10-26 (-13.88%); dentro da janela (so contagem): 0.
- Sessoes provavelmente ausentes do Ibovespa no DB do terminal (datas presentes em NEFIN **e** IDIV mas nao no Ibovespa): 3 (2012-01-02, 2012-02-22, 2020-11-20). A ausencia afeta o calendario de referencia usado neste relatorio, nao os dados em si.
- 2026-10-26: Ibovespa e IDIV caem juntos ~14% num dia (fontes independentes concordam); nao e erro isolado de uma fonte, mas nao pude confirmar externamente. Tratar como possivel evento real/artefato a verificar antes de treino/avaliacao que o inclua.
- IDIV (15 arquivos anuais 2012-2026): 3679 pontos, 2012-01-02 a 2026-10-30; datas duplicadas: 0; linhas em arquivo de ano errado: 0; nao positivos: 0; valores identicos ao dia anterior: 0.
- IDIV vs sessoes do Ibovespa: 1 sessoes sem IDIV (2017:1); 3 datas de IDIV sem sessao no Ibovespa.
  - Datas faltantes (primeiras 10): 2017-12-29
  - Datas extras (primeiras 10): 2012-01-02, 2012-02-22, 2020-11-20
- IDIV so cobre a partir de 2012: antes de jul/2012 ha apenas 2012-01..2012-06 como historico pre-janela; o IDIV e portanto pouco util como feature de treino. 
- Saltos diarios |var| > 10%: fora da janela 4 -> 2020-03-12 (-12.20%), 2020-03-13 (+10.23%), 2020-03-16 (-10.92%), 2026-10-26 (-13.57%); dentro da janela (so contagem): 1.

## 5. NEFIN

- 6367 dias, 2001-01-02 a 2026-09-08; duplicatas: 0; NaN: 0. Colunas em fracao diaria; `rf` = Risk_Free.
- **Defasagem**: o NEFIN termina em 2026-09-08, enquanto o Ibovespa vai ate 2026-10-30 (37 sessoes sem NEFIN no fim).
- Contra as sessoes do Ibovespa no intervalo: 1 sessoes sem NEFIN (2017:1); 4 datas de NEFIN sem sessao do Ibovespa.
  - Extras (primeiras 10): 2001-09-11, 2012-01-02, 2012-02-22, 2020-11-20
- Consistencia `rf` vs CDI (fora da janela selada; 1461 dias comuns dentro da janela omitidos): maior |dif| = 5.75e-05, mediana |dif| = 1.82e-06 (fracao ao dia).
- Fatores com |retorno diario| > 15%: fora da janela 0; dentro (so contagem): 0.

## 6. Tesouro Direto

- Arquivo: 178072 linhas lidas -> 178072 em `tesouro_titulos` (178023 validas, 49 marcadas invalidas); descartes na leitura: nenhum. Datas-base: 5450, 2004-12-31 a 2026-10-30.
- Todas as linhas permanecem na tabela; `valido=0` + `motivo_invalido` quando: vencimento <= data-base, PU de compra <= 0 (sem cotacao de compra; taxa obsoleta), taxa prefixada <= 0 (placeholder), taxa > 60% a.a. Motivos: {'pu_compra<=0': 49}. Taxas reais negativas (2019-2021) sao legitimas e mantidas.
- Familias usadas no 10y: pre = LTN + NTN-F; real = NTN-B Principal + NTN-B. Selic, IGPM+, Renda+ e Educa+ ficam so em `tesouro_titulos`.
- Metodo: prazo = dias corridos/365.25; para cada familia e data, titulo valido mais proximo abaixo e acima de 10,0 anos, interpolacao linear no prazo em `Taxa Compra Manha` (fracao a.a., base 252 como publicado). Empate de prazo: prefere o titulo sem cupom (LTN/NTN-B Principal). Sem titulo de um dos lados: usa o mais proximo e marca `flag` = `curto` (todos < 10a) ou `longo` (todos > 10a); `larg_*` = largura do intervalo (interp.) ou distancia a 10a (fallback). pi = (1+y_pre)/(1+y_real)-1, `pi_ok`=1 so se ambos interpolados.
- Cotacoes sao da *manha* da data-base: usaveis para decisoes no fechamento do proprio dia ou depois.

Cobertura por data (5450 datas): pre=curto/real=interp: 3557; pre=interp/real=interp: 1893.
Contra as sessoes do Ibovespa (2004-12-31 a 2026-10-30): 6 sessoes sem Tesouro (2011:4, 2016:1, 2018:1); 48 datas de Tesouro sem sessao.

**Por ano** (maturidades = par mais frequente, formato aa-mm; larg = largura mediana do intervalo em anos; dist. fallback = distancia mediana (anos) do titulo mais proximo a 10a nos dias sem bracket; ano com 2012..2018 inclui dias da janela selada, aqui so cobertura):

| ano | datas | pre bracketed | real bracketed | venc. pre (mais usado) | venc. real (mais usado) | larg pre | larg real | dist. fallback pre | dist. fallback real |
|---|---|---|---|---|---|---|---|---|---|
| 2004 | 1 | 0% | 100% | 08-01 | 09-05/15-05 | - | 6.0 | 7.0 | - |
| 2005 | 251 | 0% | 100% | 08-01 | 15-05/24-08 | - | 9.3 | 7.1 | - |
| 2006 | 248 | 0% | 100% | 12-01 | 15-05/24-08 | - | 9.3 | 4.3 | - |
| 2007 | 249 | 0% | 100% | 17-01 | 17-05/24-08 | - | 7.3 | 0.5 | - |
| 2008 | 254 | 0% | 100% | 17-01 | 17-05/24-08 | - | 7.3 | 1.5 | - |
| 2009 | 250 | 0% | 100% | 17-01 | 17-05/20-08 | - | 3.3 | 2.5 | - |
| 2010 | 251 | 83% | 100% | 17-01/21-01 | 17-05/20-08 | 4.0 | 3.3 | 3.1 | - |
| 2011 | 247 | 0% | 100% | 21-01 | 20-08/24-08 | - | 4.0 | 0.5 | - |
| 2012 | 249 | 58% | 100% | 21-01/23-01 | 20-08/24-08 | 2.0 | 4.0 | 1.2 | - |
| 2013 | 251 | 0% | 100% | 23-01 | 20-08/24-08 | - | 4.0 | 0.5 | - |
| 2014 | 253 | 93% | 100% | 23-01/25-01 | 20-08/24-08 | 2.0 | 4.0 | 1.0 | - |
| 2015 | 250 | 0% | 100% | 25-01 | 24-08/35-05 | - | 10.7 | 0.5 | - |
| 2016 | 250 | 94% | 100% | 25-01/27-01 | 24-08/26-08 | 2.0 | 2.0 | 1.0 | - |
| 2017 | 247 | 0% | 100% | 27-01 | 26-08/35-05 | - | 8.7 | 0.5 | - |
| 2018 | 246 | 90% | 100% | 27-01/29-01 | 26-08/35-05 | 2.0 | 8.7 | 1.0 | - |
| 2019 | 250 | 0% | 100% | 29-01 | 26-08/35-05 | - | 8.7 | 0.5 | - |
| 2020 | 249 | 89% | 100% | 29-01/31-01 | 26-08/30-08 | 2.0 | 4.0 | 1.1 | - |
| 2021 | 247 | 0% | 100% | 31-01 | 30-08/35-05 | - | 4.7 | 0.5 | - |
| 2022 | 250 | 86% | 100% | 31-01/33-01 | 30-08/32-08 | 2.0 | 2.7 | 1.1 | - |
| 2023 | 248 | 0% | 100% | 33-01 | 32-08/35-05 | - | 2.7 | 0.5 | - |
| 2024 | 251 | 90% | 100% | 33-01/35-01 | 32-08/35-05 | 2.0 | 2.7 | 1.0 | - |
| 2025 | 250 | 0% | 100% | 35-01 | 35-05/40-08 | - | 5.3 | 0.5 | - |
| 2026 | 208 | 90% | 100% | 35-01/37-01 | 35-05/37-05 | 2.0 | 2.0 | 1.0 | - |

Primeira data com 10y interpolado: pre 2010-03-08, real 2004-12-31. Datas sem y_pre: 0; sem y_real: 0; com pi_ok=1: 1893 (35%).
Intervalos de interpolacao largos (> 3 anos): pre 208 datas, real 4320 datas (interpolacao linear menos confiavel; filtrar por `larg_*` se necessario).

**Spread compra-venda** (`Taxa Venda` - `Taxa Compra`, bp, titulos usados, media ponderada pela interpolacao; fora da janela selada; 28140 cotacoes de titulos pre/real dentro da janela omitidas; casos com venda < compra: 0):

| era | pre (bp) | real (bp) |
|---|---|---|
| 2004-2011 | 4.8 (n=20255) | 6.0 (n=19486) |
| 2018-2020 | 12.0 (n=6612) | 12.0 (n=6826) |
| 2021-2026 | 12.0 (n=15141) | 12.0 (n=20044) |

Nota: a tabela de eras omite 2012-2018 por inteiro (a janela selada corta 2012 e 2018 ao meio); spreads dentro da janela nao sao reportados.

**Outliers do 10y** (|dy| diario > 50 bp na mesma serie; geralmente troca do par de vencimentos ou dado ruim):
- Fora da janela: 51 (2005-08-22 pre +65bp, 2005-08-23 pre -56bp, 2005-10-14 pre +68bp, 2006-03-28 pre +50bp, 2006-05-18 pre +51bp, 2006-05-23 pre +56bp, 2006-05-31 pre +73bp, 2007-08-16 pre +111bp, 2007-08-16 real +65bp, 2008-05-05 pre -52bp, 2008-07-24 pre -51bp, 2008-09-18 pre +55bp, 2008-10-08 pre +53bp, 2008-10-23 pre +170bp, 2008-10-30 pre -80bp); dentro da janela (so contagem): 21.
- Valores fora de faixa (y_pre ou y_real fora de [-5%, 40%]) fora da janela: 0.

## 7. Decisoes e pendencias

- Calendario de referencia = datas do Ibovespa; nenhum forward-fill foi aplicado a nenhuma serie (feito pelo consumidor, respeitando `disponivel_em` no IPCA).
- NEFIN termina antes das demais series; o backtest deve parar nele ou tratar o fim.
- IPCA: regra do dia 15 e conservadora mas nao verificada contra o calendario oficial do IBGE.
- 10y: interpolacao linear em prazo mistura titulos com e sem cupom (duration diferente); aceito conforme especificacao.
