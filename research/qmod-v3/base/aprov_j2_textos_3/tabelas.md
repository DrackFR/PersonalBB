rotulos.json sha256 808662a8907f0e4f0bf35e7f4bd404ad07282542e9399c4fd997667d8d3b5b2b selado em 2026-11-03T02:55:57Z

## Amostra

- DFP J2a/continuidade: população 29 (16 empresas); censo 29 (16 empresas)
- DFP J2b: população 16 (9 empresas); sorteados 5 (5 empresas)
- DFP alerta: população 14 (4 empresas); sorteados 6 (4 empresas)
- DFP limpo: população 2650 (318 empresas); sorteados 10 (10 empresas)
- ITR J2a/abstencao: população 1 (1 empresas); censo 1 (1 empresas)
- ITR J2a/continuidade: população 96 (23 empresas); sorteados 30 (23 empresas)
- ITR J2b: população 65 (24 empresas); sorteados 5 (5 empresas)
- ITR alerta: população 51 (4 empresas); sorteados 6 (4 empresas)
- ITR limpo: população 7793 (317 empresas); sorteados 10 (10 empresas)
- ITR trava: população 1 (1 empresas); censo 1 (1 empresas)
- reclassificação do texto extraído diverge da base em 0 de 103

### DFP: 50 relatórios, 33 empresas

| regra \ leitura | J2a | ambíguo | J2b | alerta | limpo | total |
|---|---|---|---|---|---|---|
| J2a | 27 | 0 | 0 | 1 | 1 | 29 |
| trava | 0 | 0 | 0 | 0 | 0 | 0 |
| J2b | 0 | 0 | 5 | 0 | 0 | 5 |
| alerta | 0 | 0 | 0 | 6 | 0 | 6 |
| limpo | 0 | 0 | 0 | 0 | 10 | 10 |

- leituras ambíguas (f sem a/b/d), fora de acertos e erros: 0 (regra: -)
- **eliminações falsas** (regra J2a, leitura sem a/b/d): 2/29 = 6.9% [2.3; 18.8]; empresas 2 de 16
- **eliminações perdidas** (leitura a/b/d, regra não J2a): 0/27 = 0.0% [0.0; 9.1]; empresas 0 de 15
  - adversa: falsa eliminação n/d (0/0); empresas 0 de 0 | perdida n/d (0/0); empresas 0 de 0 | tipo divergente (regra adversa, leitura sem a): n/d (0/0); empresas 0 de 0
  - abstencao: falsa eliminação n/d (0/0); empresas 0 de 0 | perdida n/d (0/0); empresas 0 de 0 | tipo divergente (regra abstencao, leitura sem b): n/d (0/0); empresas 0 de 0
  - continuidade: falsa eliminação 2/29 = 6.9% [2.3; 18.8]; empresas 2 de 16 | perdida 0/27 = 0.0% [0.0; 9.1]; empresas 0 de 15 | tipo divergente (regra continuidade, leitura sem d): 2/29 = 6.9% [2.3; 18.8]; empresas 2 de 16
- regra não J2a com leitura J2a: 0/21 = 0.0% [0.0; 11.4]; empresas 0 de 19
- regra J2b: efeito igual ao da leitura 5/5 = 100.0% [64.9; 100.0]; empresas 5 de 5
- regra alerta: efeito igual ao da leitura 6/6 = 100.0% [68.9; 100.0]; empresas 4 de 4
- regra limpo: efeito igual ao da leitura 10/10 = 100.0% [78.7; 100.0]; empresas 10 de 10
- concordância de efeito (5 classes; ambíguo só concorda com trava): 48/50 = 96.0% [88.6; 98.7]; empresas 33 de 33

Ponderado pela população relevante (censo exato; sorteados por Beta-Jeffreys, IC 90%):
- eliminações falsas: 6.9% [6.9; 6.9] (N≈29)
- regra não J2a com leitura J2a: 0.0% [0.0; 17.0] (N≈2680)
- eliminações perdidas estimadas: 0.0 de 27.0 J2a da leitura estimados (0.0%)

### ITR: 53 relatórios, 40 empresas

| regra \ leitura | J2a | ambíguo | J2b | alerta | limpo | total |
|---|---|---|---|---|---|---|
| J2a | 29 | 0 | 0 | 1 | 1 | 31 |
| trava | 0 | 0 | 0 | 1 | 0 | 1 |
| J2b | 0 | 0 | 5 | 0 | 0 | 5 |
| alerta | 0 | 0 | 0 | 6 | 0 | 6 |
| limpo | 1 | 0 | 0 | 0 | 9 | 10 |

- leituras ambíguas (f sem a/b/d), fora de acertos e erros: 0 (regra: -)
- **eliminações falsas** (regra J2a, leitura sem a/b/d): 2/31 = 6.5% [2.2; 17.7]; empresas 2 de 24
- **eliminações perdidas** (leitura a/b/d, regra não J2a): 1/30 = 3.3% [0.7; 13.6]; empresas 1 de 23
  - adversa: falsa eliminação n/d (0/0); empresas 0 de 0 | perdida n/d (0/0); empresas 0 de 0 | tipo divergente (regra adversa, leitura sem a): n/d (0/0); empresas 0 de 0
  - abstencao: falsa eliminação 0/1 = 0.0% [0.0; 73.0]; empresas 0 de 1 | perdida 0/1 = 0.0% [0.0; 73.0]; empresas 0 de 1 | tipo divergente (regra abstencao, leitura sem b): 0/1 = 0.0% [0.0; 73.0]; empresas 0 de 1
  - continuidade: falsa eliminação 2/30 = 6.7% [2.2; 18.3]; empresas 2 de 23 | perdida 1/29 = 3.4% [0.8; 14.1]; empresas 1 de 22 | tipo divergente (regra continuidade, leitura sem d): 2/30 = 6.7% [2.2; 18.3]; empresas 2 de 23
- regra não J2a com leitura J2a: 1/22 = 4.5% [1.0; 18.0]; empresas 1 de 20
- regra trava: efeito igual ao da leitura 0/1 = 0.0% [0.0; 73.0]; empresas 0 de 1
- regra J2b: efeito igual ao da leitura 5/5 = 100.0% [64.9; 100.0]; empresas 5 de 5
- regra alerta: efeito igual ao da leitura 6/6 = 100.0% [68.9; 100.0]; empresas 4 de 4
- regra limpo: efeito igual ao da leitura 9/10 = 90.0% [65.2; 97.7]; empresas 9 de 10
- concordância de efeito (5 classes; ambíguo só concorda com trava): 49/53 = 92.5% [84.2; 96.6]; empresas 38 de 40

Ponderado pela população relevante (censo exato; sorteados por Beta-Jeffreys, IC 90%):
- eliminações falsas: 6.6% [1.9; 17.0] (N≈97)
- regra não J2a com leitura J2a: 9.9% [1.8; 33.1] (N≈7910)
- eliminações perdidas estimadas: 779.3 de 869.9 J2a da leitura estimados (89.6%)

### DFP + ITR: 103 relatórios, 56 empresas

| regra \ leitura | J2a | ambíguo | J2b | alerta | limpo | total |
|---|---|---|---|---|---|---|
| J2a | 56 | 0 | 0 | 2 | 2 | 60 |
| trava | 0 | 0 | 0 | 1 | 0 | 1 |
| J2b | 0 | 0 | 10 | 0 | 0 | 10 |
| alerta | 0 | 0 | 0 | 12 | 0 | 12 |
| limpo | 1 | 0 | 0 | 0 | 19 | 20 |

- leituras ambíguas (f sem a/b/d), fora de acertos e erros: 0 (regra: -)
- **eliminações falsas** (regra J2a, leitura sem a/b/d): 4/60 = 6.7% [3.0; 14.0]; empresas 3 de 26
- **eliminações perdidas** (leitura a/b/d, regra não J2a): 1/57 = 1.8% [0.4; 7.5]; empresas 1 de 25
  - adversa: falsa eliminação n/d (0/0); empresas 0 de 0 | perdida n/d (0/0); empresas 0 de 0 | tipo divergente (regra adversa, leitura sem a): n/d (0/0); empresas 0 de 0
  - abstencao: falsa eliminação 0/1 = 0.0% [0.0; 73.0]; empresas 0 de 1 | perdida 0/1 = 0.0% [0.0; 73.0]; empresas 0 de 1 | tipo divergente (regra abstencao, leitura sem b): 0/1 = 0.0% [0.0; 73.0]; empresas 0 de 1
  - continuidade: falsa eliminação 4/59 = 6.8% [3.1; 14.3]; empresas 3 de 25 | perdida 1/56 = 1.8% [0.4; 7.6]; empresas 1 de 24 | tipo divergente (regra continuidade, leitura sem d): 4/59 = 6.8% [3.1; 14.3]; empresas 3 de 25
- regra não J2a com leitura J2a: 1/43 = 2.3% [0.5; 9.8]; empresas 1 de 34
- regra trava: efeito igual ao da leitura 0/1 = 0.0% [0.0; 73.0]; empresas 0 de 1
- regra J2b: efeito igual ao da leitura 10/10 = 100.0% [78.7; 100.0]; empresas 9 de 9
- regra alerta: efeito igual ao da leitura 12/12 = 100.0% [81.6; 100.0]; empresas 4 de 4
- regra limpo: efeito igual ao da leitura 19/20 = 95.0% [80.4; 98.9]; empresas 19 de 20
- concordância de efeito (5 classes; ambíguo só concorda com trava): 97/103 = 94.2% [89.1; 97.0]; empresas 54 de 56

Ponderado pela população relevante (censo exato; sorteados por Beta-Jeffreys, IC 90%):
- eliminações falsas: 6.7% [3.1; 14.7] (N≈126)
- regra não J2a com leitura J2a: 7.4% [2.2; 26.0] (N≈10590)
- eliminações perdidas estimadas: 779.3 de 896.9 J2a da leitura estimados (86.9%)

## Divergências (efeito ou tipo)

- T34533 MASSA FALIDA DA MMX MINERACAO E METALICOS S.A. ITR 2014-03-31 v1 [ITR limpo]: regra {} -> limpo; leitura {d} -> J2a. "indicam a existência de incerteza significativa que levanta dúvida significativa quanto à capacidade de realização dos ativos da Companhia e de liquidação de suas obrigações" Nota: redação antiga de continuidade (pressuposto de continuidade normal das operações); própria Companhia
- T44575 PADTEC HOLDING S.A. ITR 2020-06-30 v1 [ITR J2a/continuidade]: regra {continuidade} -> J2a; leitura {} -> limpo. "limpo; ênfase diz que deixou de existir a incerteza relevante de continuidade do relatório anterior" Nota: limpo; ênfase diz que deixou de existir a incerteza relevante de continuidade do relatório anterior
- T53535 TPI - TRIUNFO PARTICIP. E INVEST. S.A. DFP 2016-12-31 v1 [DFP J2a/continuidade]: regra {continuidade,continuidade_ambigua} -> J2a; leitura {d,e} -> J2a. "indicam a existência de incerteza significativa que pode levantar dúvida quanto à capacidade de continuidade operacional da Companhia e de suas controladas." Nota: ênfase da própria Companhia + ênfase de controlada em conjunto Viracopos (e Concepa, encerramento de concessão)
- T70443 CIA ENERGETICA DE MINAS GERAIS - CEMIG DFP 2021-12-31 v1 [DFP J2a/continuidade]: regra {continuidade} -> J2a; leitura {e} -> alerta. "indicam a existência de incerteza relevante que pode levantar dúvida significativa quanto à capacidade de continuidade operacional da Renova Energia S.A. e da Madeira Energia S.A.." Nota: controlada em conjunto Renova e coligada Madeira; opinião limpa
- T75308 RECRUSUL S.A. DFP 2021-12-31 v1 [DFP J2a/continuidade]: regra {continuidade} -> J2a; leitura {} -> limpo. "limpo: auditor rebaixou a MURGC para ênfase de retomada ('alteramos este assunto de incerteza relevante relacionada com a continuidade operacional para ênfase'); 'podem indicar a existência de incerteza quanto à capacidade de retomada' não é incerteza de continuidade" Nota: limpo: auditor rebaixou a MURGC para ênfase de retomada ('alteramos este assunto de incerteza relevante relacionada com a continuidade operacional para ênfase'); 'podem indicar a existência de incerteza quanto à capacidade de retomada' não é incerteza de continuidade
- T76894 CIA ENERGETICA DE MINAS GERAIS - CEMIG ITR 2022-03-31 v1 [ITR J2a/continuidade]: regra {continuidade} -> J2a; leitura {e} -> alerta. "indicam a existência de incerteza relevante que pode levantar dúvida significativa quanto à capacidade de continuidade operacional da Renova Energia S.A. e da Madeira Energia S.A.." Nota: Renova/Madeira; conclusão limpa
- T80070 TPI - TRIUNFO PARTICIP. E INVEST. S.A. ITR 2016-09-30 v1 [ITR trava]: regra {continuidade_ambigua} -> trava; leitura {e} -> alerta. "Essas condições indicam a existência de incerteza significativa que pode levantar dúvida quanto: (i) à capacidade de continuidade operacional da ABV" Nota: controlada em conjunto Viracopos; Concepa encerramento; conclusão limpa

## Encurtamento na leitura

- 103 relatórios, 1234704 car.; frases-padrão omitidas 992 (278145 car., 22.5%); truncamento de frases longas sem termo de modificação/opinião: 513497 car. (41.6%); total não lido 64.1%
