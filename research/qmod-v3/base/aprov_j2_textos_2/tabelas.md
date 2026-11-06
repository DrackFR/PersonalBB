rotulos.json sha256 ae9951e872c78889656e343e865bec20638957f2f8cfe4313699fd57e2eaa93e selado em 2026-11-03T02:24:06Z

## Amostra

- adversa/ate2015: alvo 0; candidatos novos 10 (relevantes 0); sorteados 0 (relevantes 0; DFP 0, ITR 0; empresas 0)
- adversa/pos2015: alvo 4; candidatos novos 92 (relevantes 4); sorteados 4 (relevantes 4; DFP 1, ITR 3; empresas 1)
- abstencao/ate2015: alvo 4; candidatos novos 208 (relevantes 5); sorteados 4 (relevantes 4; DFP 0, ITR 4; empresas 4)
- abstencao/pos2015: alvo 6; candidatos novos 572 (relevantes 8); sorteados 6 (relevantes 6; DFP 1, ITR 5; empresas 6)
- continuidade/ate2015: alvo 13; candidatos novos 291 (relevantes 22); sorteados 13 (relevantes 13; DFP 6, ITR 7; empresas 10)
- continuidade/pos2015: alvo 23; candidatos novos 2471 (relevantes 125); sorteados 23 (relevantes 23; DFP 10, ITR 13; empresas 21)
- ressalva/ate2015: alvo 5; candidatos novos 874 (relevantes 19); sorteados 5 (relevantes 5; DFP 3, ITR 2; empresas 5)
- ressalva/pos2015: alvo 10; candidatos novos 662 (relevantes 60); sorteados 10 (relevantes 10; DFP 3, ITR 7; empresas 10)
- limpo/ate2015: alvo 10; candidatos novos 12348 (relevantes 2455); sorteados 10 (relevantes 10; DFP 5, ITR 5; empresas 10)
- limpo/pos2015: alvo 20; candidatos novos 24636 (relevantes 7278); sorteados 20 (relevantes 20; DFP 10, ITR 10; empresas 20)
- população relevante por estrato: abstencao/ate2015 6, abstencao/pos2015 10, adversa/pos2015 7, continuidade/ate2015 24, continuidade/pos2015 133, limpo/ate2015 2463, limpo/pos2015 7296, ressalva/ate2015 22, ressalva/pos2015 68

## Efeito J2 (linhas = regra classes_ampliada, colunas = leitura)

| regra \ leitura | J2a | J2b | limpo | total |
|---|---|---|---|---|
| J2a | 45 | 0 | 5 | 50 |
| J2b | 0 | 15 | 0 | 15 |
| limpo | 0 | 0 | 30 | 30 |

- eliminações falsas (regra J2a, leitura não J2a): 5/50 = 10.0% [5.0; 19.2]
  - leitura limpa: 5; leitura J2b (troca J2b->J2a): 0
- eliminações perdidas entre as J2a da leitura: 0/45 = 0.0% [0.0; 5.7]
- amostra limpa: leitura J2a 0/30 = 0.0% [0.0; 8.3]; leitura J2a ou J2b 0/30 = 0.0% [0.0; 8.3]
- regra J2b: leitura J2a (troca J2a->J2b) 0/15 = 0.0% [0.0; 15.3]; leitura limpa (falsa trava) 0/15 = 0.0% [0.0; 15.3]
- concordância de efeito: 90/95 = 94.7% [89.6; 97.4]

## Por tipo (toda a amostra)

| tipo | FP: regra acha, leitura não | FN: leitura acha, regra não |
|---|---|---|
| adversa | 0/4 = 0.0% [0.0; 40.3] | 0/4 = 0.0% [0.0; 40.3] |
| abstencao | 1/10 = 10.0% [2.3; 34.8] | 0/9 = 0.0% [0.0; 23.1] |
| continuidade | 5/41 = 12.2% [6.1; 23.0] | 0/36 = 0.0% [0.0; 7.0] |
| ressalva | 0/17 = 0.0% [0.0; 13.7] | 0/17 = 0.0% [0.0; 13.7] |

## Por estrato: efeito igual ao da leitura

- abstencao/ate2015: 4/4 = 100.0% [59.7; 100.0]
- abstencao/pos2015: 5/6 = 83.3% [49.8; 96.2]
- adversa/pos2015: 4/4 = 100.0% [59.7; 100.0]
- continuidade/ate2015: 12/13 = 92.3% [71.8; 98.3]
- continuidade/pos2015: 20/23 = 87.0% [71.5; 94.7]
- limpo/ate2015: 10/10 = 100.0% [78.7; 100.0]
- limpo/pos2015: 20/20 = 100.0% [88.1; 100.0]
- ressalva/ate2015: 5/5 = 100.0% [64.9; 100.0]
- ressalva/pos2015: 10/10 = 100.0% [78.7; 100.0]

## Ponderado pelos tamanhos dos estratos na população relevante (IC 90% por simulação Beta-Jeffreys)

- eliminações falsas entre as J2a da regra: 11.6% [6.4; 23.9] (N=180)
- regra J2b com leitura J2a: 0.0% [0.0; 15.9] (N=90)
- regra limpa com leitura J2a: 0.0% [0.0; 8.7] (N=9759)
- regra limpa com leitura J2a ou J2b: 0.0% [0.0; 8.9] (N=9759)
- eliminações perdidas estimadas na população: 0 de 159 J2a lidos estimados = 0.0%

## Erros e divergências de tipo

- S16914 GAFISA S.A. ITR 2019-09-30 [abstencao/pos2015]: regra {abstencao} / leitura {}: falsa eliminação. Nota: limpo; ênfase OCPC04 (outro assunto); comparativos reapresentados não revisados ('não expressamos opinião ou nenhuma outra forma de asseguração') não é modificação
- S19479 GRUPO CASAS BAHIA S.A. - EM RECUPERAÇÃO JUDICIAL ITR 2026-06-30 [abstencao/pos2015]: regra {abstencao,continuidade} / leitura {abstencao}: acerto. Nota: abstenção de conclusão em ITR cuja base é a incerteza de continuidade (subtítulo MURGC dentro da base); pela convenção da 1ª rodada d=não; efeito J2a de qualquer forma
- S42396 ENAUTA PARTICIPAÇÕES S.A. DFP 2019-12-31 [continuidade/pos2015]: regra {continuidade} / leitura {}: falsa eliminação. Nota: limpo; título 'Incerteza relevante relacionada com a continuidade operacional' solto, sem nenhum texto (seguido direto de PAA): não afirma incerteza -> d=não (ambíguo)
- S79976 LIGHT S.A. - EM RECUPERAÇÃO JUDICIAL ITR 2016-03-31 [continuidade/pos2015]: regra {continuidade} / leitura {}: falsa eliminação. Nota: limpo; ênfases de reapresentação e leis/regulamentos; continuidade só da Renova (controlada em conjunto indireta)
- S84947 CIA ENERGETICA DE MINAS GERAIS - CEMIG DFP 2019-12-31 [continuidade/pos2015]: regra {continuidade} / leitura {}: falsa eliminação. Nota: limpo; continuidade só da Renova (controlada em conjunto)
- S89909 LIGHT S.A. - EM RECUPERAÇÃO JUDICIAL DFP 2015-12-31 [continuidade/ate2015]: regra {continuidade} / leitura {}: falsa eliminação. Nota: limpo; relatório reemitido que substitui o anterior 'com ressalva' (referência); continuidade só da Renova

## Continuidade de terceiro (anotada, fora do J2a pela política)

- S43504 CIA ENERGETICA DE MINAS GERAIS - CEMIG 2012-09-30: regra {abstencao}: ênfase: a controlada indireta em conjunto Madeira Energia 'depende do suporte financeiro de seus acionistas e/ou da obtenção de empréstimos com terceiros para continuar operando'
- S79976 LIGHT S.A. - EM RECUPERAÇÃO JUDICIAL 2016-03-31: regra {continuidade}: Incerteza significativa que pode levar dúvida à capacidade de continuidade operacional da controlada em conjunto indireta Renova Energia S.A.
- S84947 CIA ENERGETICA DE MINAS GERAIS - CEMIG 2019-12-31: regra {continuidade}: Ênfase Risco de continuidade operacional da controlada em conjunto Renova Energia S.A. ... incerteza relevante que pode levantar dúvida significativa quanto à sua capacidade de continuidade operacional.
- S86878 CENTRAIS ELET BRAS S.A. - ELETROBRAS 2016-09-30: regra {ressalva}: (ii) Continuidade operacional de empresas controladas e coligadas ... depende da manutenção do suporte financeiro por parte de terceiros, da Companhia e/ou demais acionistas.
- S89909 LIGHT S.A. - EM RECUPERAÇÃO JUDICIAL 2015-12-31: regra {continuidade}: Incerteza significativa que pode levar dúvida à capacidade de continuidade operacional da controlada em conjunto indireta Renova S.A.

## Encurtamento na leitura

- 95 relatórios, 911578 caracteres; frases-padrão omitidas 839 (265430 car., 29.1%); frases longas sem termo de modificação truncadas: 264257 car. (29.0%)
