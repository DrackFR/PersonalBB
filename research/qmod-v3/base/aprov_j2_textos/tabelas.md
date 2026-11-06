## Por tipo (regra = classes_ampliada)

### Amostra sinalizados (40)

| tipo | FP: regra acha, leitura não | FN: leitura acha, regra não |
|---|---|---|
| adversa | 0/5 = 0.0% [0.0; 35.1] | 0/5 = 0.0% [0.0; 35.1] |
| abstencao | 7/10 = 70.0% [44.2; 87.3] | 0/3 = 0.0% [0.0; 47.4] |
| continuidade | 6/19 = 31.6% [17.3; 50.4] | 0/13 = 0.0% [0.0; 17.2] |
| ressalva | 0/13 = 0.0% [0.0; 17.2] | 0/13 = 0.0% [0.0; 17.2] |

### Amostra limpos (15)

| tipo | FP: regra acha, leitura não | FN: leitura acha, regra não |
|---|---|---|
| adversa | n/d (0/0) | n/d (0/0) |
| abstencao | n/d (0/0) | n/d (0/0) |
| continuidade | n/d (0/0) | n/d (0/0) |
| ressalva | n/d (0/0) | n/d (0/0) |

## Efeito J2 (linhas = regra, colunas = leitura)


### classe_ampliada

| regra \ leitura | J2a | J2b | limpo | total |
|---|---|---|---|---|
| J2a | 18 | 1 | 11 | 30 |
| J2b | 0 | 10 | 0 | 10 |
| limpo | 0 | 0 | 15 | 15 |

- eliminações falsas (regra J2a, leitura não J2a): 12/30 = 40.0% [26.7; 54.9]
  - das quais regra J2a com leitura limpa: 11; com leitura J2b (troca): 1
- eliminações perdidas (leitura J2a, regra não J2a): 0/18 = 0.0% [0.0; 13.1]
- regra J2b com leitura J2a (troca J2a->J2b): 0/10 = 0.0% [0.0; 21.3]
- regra limpa com leitura J2a ou J2b: 0/15 = 0.0% [0.0; 15.3]
- concordância de efeito: 43/55 = 78.2% [67.8; 85.9]

### classe

| regra \ leitura | J2a | J2b | limpo | total |
|---|---|---|---|---|
| J2a | 12 | 0 | 6 | 18 |
| J2b | 1 | 11 | 0 | 12 |
| limpo | 5 | 0 | 20 | 25 |

- eliminações falsas (regra J2a, leitura não J2a): 6/18 = 33.3% [18.3; 52.7]
  - das quais regra J2a com leitura limpa: 6; com leitura J2b (troca): 0
- eliminações perdidas (leitura J2a, regra não J2a): 6/18 = 33.3% [18.3; 52.7]
- regra J2b com leitura J2a (troca J2a->J2b): 1/12 = 8.3% [1.9; 30.1]
- regra limpa com leitura J2a ou J2b: 5/25 = 20.0% [10.1; 35.8]
- concordância de efeito: 43/55 = 78.2% [67.8; 85.9]

### classe_literal

| regra \ leitura | J2a | J2b | limpo | total |
|---|---|---|---|---|
| J2a | 12 | 4 | 14 | 30 |
| J2b | 1 | 7 | 1 | 9 |
| limpo | 5 | 0 | 11 | 16 |

- eliminações falsas (regra J2a, leitura não J2a): 18/30 = 60.0% [45.1; 73.3]
  - das quais regra J2a com leitura limpa: 14; com leitura J2b (troca): 4
- eliminações perdidas (leitura J2a, regra não J2a): 6/18 = 33.3% [18.3; 52.7]
- regra J2b com leitura J2a (troca J2a->J2b): 1/9 = 11.1% [2.5; 37.7]
- regra limpa com leitura J2a ou J2b: 5/16 = 31.2% [16.1; 51.8]
- concordância de efeito: 30/55 = 54.5% [43.5; 65.1]

## Por estrato (classe efetiva ampliada): efeito igual ao da leitura

- abstencao/ate2015: 1/3 = 33.3% [7.8; 74.6]
- abstencao/pos2015: 2/6 = 33.3% [11.7; 65.3]
- adversa/ate2015: 2/2 = 100.0% [42.5; 100.0]
- adversa/pos2015: 3/3 = 100.0% [52.6; 100.0]
- continuidade/ate2015: 2/4 = 50.0% [18.2; 81.8]
- continuidade/pos2015: 8/12 = 66.7% [43.1; 84.1]
- limpo/ate2015: 4/4 = 100.0% [59.7; 100.0]
- limpo/pos2015: 11/11 = 100.0% [80.3; 100.0]
- ressalva/ate2015: 3/3 = 100.0% [52.6; 100.0]
- ressalva/pos2015: 7/7 = 100.0% [72.1; 100.0]

## Sensibilidade: continuidade de controlada/investida contada como (d): muda 2 rótulo(s) de efeito: R37905 limpo->J2a (regra J2a), R99721 limpo->J2a (regra J2a)
- eliminações falsas nessa leitura: 10/30 = 33.3% [21.1; 48.3]

## Divergências

- R05693 CESP - CIA ENERGETICA DE SAO PAULO DFP 2013-12-31: regra {abstencao} / leitura {}
- R07158 GAFISA S.A. DFP 2018-12-31: regra {abstencao} / leitura {}
- R13193 TECNISA S.A. DFP 2017-12-31: regra {abstencao} / leitura {}
- R30563 COSAN S.A. DFP 2013-12-31: regra {abstencao} / leitura {}
- R37905 EQUATORIAL ENERGIA S.A. ITR 2014-03-31: regra {continuidade} / leitura {}
- R63535 BRADESPAR S.A. DFP 2017-12-31: regra {continuidade} / leitura {}
- R63693 JBS S.A. ITR 2017-06-30: regra {abstencao,ressalva} / leitura {ressalva}
- R68240 CAGECE - CIA DE AGUA E ESGOTO DO CEARA ITR 2014-03-31: regra {abstencao,adversa,ressalva} / leitura {adversa,ressalva}
- R80635 BCO BRADESCO S.A. DFP 2019-12-31: regra {continuidade} / leitura {}
- R97608 MILLS LOCAÇÃO, SERVIÇOS E LOGÍSTICA S.A. DFP 2016-12-31: regra {continuidade} / leitura {}
- R99131 TUPY S.A. DFP 2016-12-31: regra {continuidade} / leitura {}
- R99235 FOCUS ENERGIA HOLDING PARTICIPAÇÕES S.A. DFP 2019-12-31: regra {abstencao} / leitura {}
- R99721 CIA ENERGETICA DE MINAS GERAIS - CEMIG DFP 2015-12-31: regra {continuidade} / leitura {}
