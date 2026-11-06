# Aprovação J5: juros pagos nos DFC, leitura às cegas

Gerado em 2026-11-03T05:38:34Z. Regra congelada: `cvm_financeiro.py` sha256 `f0552ccd41f5ca5de09345e8c6d04038abe7e738b333c88a7a1a495a8e52c797`; `regra_juros` sha256 `337592481a3a443c346bcac5382a94eb8cb54d68ae70a47561f12535755bc666`. Rótulos selados: `87799244d76aef0bf723e9d7eaf0dd850cc1d6c61c0c58f8512893a1b1c7592f rotulos.json selado_em 2026-11-03T05:38:34Z`.
Nada aqui calcula retorno. Intervalos: Wilson 90%. Valores em R$ mil.

## Amostra e populações

Estratos disjuntos (S3 antes de S1 antes de S2). N = documentos do estrato na população do modelo; empresas = empresas distintas; a amostra tem uma empresa por estrato.

| Documento | Estrato | N docs | N empresas | n amostra | soma dos pesos |
|---|---|---|---|---|---|
| DFP | S1 | 985 | 192 | 25 | 985.0 |
| DFP | S2 | 113 | 36 | 25 | 113.0 |
| DFP | S3 | 296 | 70 | 10 | 296.0 |
| ITR | S1 | 2674 | 198 | 25 | 2674.0 |
| ITR | S2 | 352 | 50 | 25 | 352.0 |
| ITR | S3 | 974 | 90 | 10 | 974.0 |

Tamanhos nominais (sobrepostos) e funil da população: ver `aprov_j5_chave/chave.json` (`nominal`, `funil`).

## DFP

Documentos: 60; empresas: 58; linhas rotuladas: 2510 (das quais 0 são filhas de uma linha J e ficam fora das taxas de linha).

### Linhas: regra x leitor

| Regra \ Leitor | J | M | A | N | total |
|---|---|---|---|---|---|
| usada | 38 | 2 | 7 | 0 | 47 |
| misto_principal | 0 | 3 | 0 | 0 | 3 |
| arrendamento | 7 | 0 | 0 | 0 | 7 |
| positivo_excluido | 1 | 0 | 0 | 0 | 1 |
| nao_candidata | 8 | 3 | 1 | 2440 | 2452 |
| total | 54 | 8 | 8 | 2440 | 2510 |

Taxas por linha (Wilson 90%); denominadores em linhas, em documentos e em empresas:

| Taxa | linhas | documentos | empresas |
|---|---|---|---|
| Precisão: linha usada pela regra que o leitor rotulou J | 38/47 = 80.9% [69.8%-88.5%] | 30/34 = 88.2% [76.2%-94.6%] | 29/33 = 87.9% [75.6%-94.4%] |
| Linha usada pela regra que o leitor rotulou M | 2/47 = 4.3% [1.4%-12.1%] | 2/34 = 5.9% [2.0%-16.3%] | 2/33 = 6.1% [2.0%-16.8%] |
| Linha usada pela regra que o leitor rotulou A | 7/47 = 14.9% [8.3%-25.3%] | 6/34 = 17.6% [9.4%-30.7%] | 6/33 = 18.2% [9.7%-31.5%] |
| Linha usada pela regra que o leitor rotulou N | 0/47 = 0.0% [0.0%-5.4%] | 0/34 = 0.0% [0.0%-7.4%] | 0/33 = 0.0% [0.0%-7.6%] |
| Cobertura: linha J do leitor que a regra usou | 38/54 = 70.4% [59.4%-79.4%] | 30/37 = 81.1% [68.5%-89.4%] | 29/35 = 82.9% [70.1%-90.9%] |
| Linha J do leitor que a regra marcou misto_principal/arrendamento | 7/54 = 13.0% [7.2%-22.3%] | 7/37 = 18.9% [10.6%-31.5%] | 7/35 = 20.0% [11.2%-33.1%] |
| Linha J do leitor que a regra marcou positivo_excluido | 1/54 = 1.9% [0.4%-7.9%] | 1/37 = 2.7% [0.6%-11.2%] | 1/35 = 2.9% [0.6%-11.8%] |
| Linha J do leitor que a regra nem examinou | 8/54 = 14.8% [8.6%-24.4%] | 7/37 = 18.9% [10.6%-31.5%] | 7/35 = 20.0% [11.2%-33.1%] |
| Linha marcada pela regra (misto/arrendamento) que o leitor rotulou J | 7/10 = 70.0% [44.2%-87.3%] | 7/10 = 70.0% [44.2%-87.3%] | 7/10 = 70.0% [44.2%-87.3%] |
| Linha marcada pela regra (misto/arrendamento) que o leitor rotulou M | 3/10 = 30.0% [12.7%-55.8%] | 3/10 = 30.0% [12.7%-55.8%] | 3/10 = 30.0% [12.7%-55.8%] |
| Linha marcada pela regra (misto/arrendamento) que o leitor rotulou N | 0/10 = 0.0% [0.0%-21.3%] | 0/10 = 0.0% [0.0%-21.3%] | 0/10 = 0.0% [0.0%-21.3%] |
| Linha marcada pela regra (misto/arrendamento) que o leitor rotulou A | 0/10 = 0.0% [0.0%-21.3%] | 0/10 = 0.0% [0.0%-21.3%] | 0/10 = 0.0% [0.0%-21.3%] |

### Documentos: jp da regra x total do leitor

| Medida | documentos | empresas |
|---|---|---|
| Dentro de ±5% do total do leitor (inclui ambos zero) | 43/60 = 71.7% [61.3%-80.1%] | 43/58 = 74.1% [63.8%-82.4%] |
| Dentro de ±20% (inclui ambos zero) | 45/60 = 75.0% [64.9%-83.0%] | 44/58 = 75.9% [65.6%-83.8%] |
| Dentro de ±5%, só documentos com algum valor (regra ou leitor > 0) | 23/40 = 57.5% [44.6%-69.5%] | 23/38 = 60.5% [47.2%-72.4%] |
| Dentro de ±20%, só documentos com algum valor | 25/40 = 62.5% [49.5%-73.9%] | 24/38 = 63.2% [49.8%-74.8%] |
| Falso 'ausente': regra sem juros e leitor com J (sobre os docs sem juros na regra) | 6/26 = 23.1% [12.4%-38.8%] | 6/26 = 23.1% [12.4%-38.8%] |
| Regra achou linhas e o leitor não achou J (sobre os docs com juros na regra) | 5/34 = 14.7% [7.3%-27.3%] | 5/33 = 15.2% [7.6%-28.0%] |
| Leitor com J e regra sem juros (sobre os docs com J do leitor) | 6/35 = 17.1% [9.1%-29.9%] | 6/33 = 18.2% [9.7%-31.5%] |

Por estrato da amostra (sem ponderar):

| Estrato | docs | ±5% | ±20% | falso ausente | regra achou, leitor não |
|---|---|---|---|---|---|
| S1 | 25 | 19/25 = 76.0% [59.9%-87.0%] | 19/25 = 76.0% [59.9%-87.0%] | 0 | 5 |
| S2 | 25 | 19/25 = 76.0% [59.9%-87.0%] | 19/25 = 76.0% [59.9%-87.0%] | 6 | 0 |
| S3 | 10 | 5/10 = 50.0% [26.9%-73.1%] | 7/10 = 70.0% [44.2%-87.3%] | 0 | 0 |

### Versão ponderada pela população (pesos = tamanho do estrato / amostra)

Intervalo de Wilson 90% com n efetivo de Kish; os pesos somam o tamanho estimado da população do grupo.

| Medida | estimativa ponderada |
|---|---|
| Dentro de ±5% | 66.3% [51.5%-78.5%] (n efetivo 30.9; população est. 1394) |
| Dentro de ±20% | 70.5% [55.8%-81.9%] (n efetivo 30.9; população est. 1394) |
| Regra sem juros e leitor com J (sobre todos os docs) | 2.0% [0.3%-11.4%] (n efetivo 30.9; população est. 1394) |
| Regra achou linhas e leitor sem J (sobre todos os docs) | 18.7% [9.9%-32.6%] (n efetivo 30.9; população est. 1394) |
| Falso 'ausente' entre os docs sem juros na regra | 19.2% [7.0%-43.0%] (n efetivo 11.7; população est. 145) |
| Leitor sem J entre os docs com juros na regra | 20.9% [10.8%-36.5%] (n efetivo 25.6; população est. 1249) |

### Efeito no insumo de cobertura do J5 (juros pagos do documento)

Mudança 'material' = diferença de mais de 20% no total de juros pagos, ou a regra sem juros e o leitor com (cobertura indefinida na regra) ou o contrário. EBIT não entra. No TTM, o ITR é acumulado do ano + exercício anterior - acumulado do ano anterior: o erro de um documento chega ao TTM só em parte.

| Classe | documentos | ponderado |
|---|---|---|
| ambos zero | 20/60 = 33.3% [24.2%-43.9%] | 8.4% [3.2%-20.3%] (n efetivo 30.9; população est. 1394) |
| igual (±5%) | 23/60 = 38.3% [28.7%-48.9%] | 57.9% [43.2%-71.3%] (n efetivo 30.9; população est. 1394) |
| moderada (5-20%) | 2/60 = 3.3% [1.1%-9.6%] | 4.2% [1.1%-14.6%] (n efetivo 30.9; população est. 1394) |
| material (>20%) | 4/60 = 6.7% [3.0%-14.0%] | 8.8% [3.4%-20.8%] (n efetivo 30.9; população est. 1394) |
| material: regra sem juros, leitor com | 6/60 = 10.0% [5.3%-18.2%] | 2.0% [0.3%-11.4%] (n efetivo 30.9; população est. 1394) |
| material: regra com juros, leitor sem | 5/60 = 8.3% [4.1%-16.1%] | 18.7% [9.9%-32.6%] (n efetivo 30.9; população est. 1394) |
| **material (soma das três últimas)** | 15/60 = 25.0% [17.0%-35.1%] | 29.5% [18.1%-44.2%] (n efetivo 30.9; população est. 1394) |

Entre os materiais, a regra subestima os juros (cobertura superestimada) em 9 de 15 documentos.

## ITR

Documentos: 60; empresas: 58; linhas rotuladas: 2272 (das quais 0 são filhas de uma linha J e ficam fora das taxas de linha).

### Linhas: regra x leitor

| Regra \ Leitor | J | M | A | N | total |
|---|---|---|---|---|---|
| usada | 34 | 3 | 5 | 0 | 42 |
| misto_principal | 0 | 0 | 0 | 0 | 0 |
| arrendamento | 11 | 0 | 0 | 0 | 11 |
| positivo_excluido | 0 | 0 | 0 | 0 | 0 |
| nao_candidata | 7 | 3 | 6 | 2203 | 2219 |
| total | 52 | 6 | 11 | 2203 | 2272 |

Taxas por linha (Wilson 90%); denominadores em linhas, em documentos e em empresas:

| Taxa | linhas | documentos | empresas |
|---|---|---|---|
| Precisão: linha usada pela regra que o leitor rotulou J | 34/42 = 81.0% [69.2%-88.9%] | 28/35 = 80.0% [66.9%-88.8%] | 27/34 = 79.4% [66.1%-88.4%] |
| Linha usada pela regra que o leitor rotulou M | 3/42 = 7.1% [2.9%-16.6%] | 3/35 = 8.6% [3.5%-19.6%] | 3/34 = 8.8% [3.6%-20.1%] |
| Linha usada pela regra que o leitor rotulou A | 5/42 = 11.9% [5.9%-22.5%] | 5/35 = 14.3% [7.1%-26.6%] | 5/34 = 14.7% [7.3%-27.3%] |
| Linha usada pela regra que o leitor rotulou N | 0/42 = 0.0% [0.0%-6.1%] | 0/35 = 0.0% [0.0%-7.2%] | 0/34 = 0.0% [0.0%-7.4%] |
| Cobertura: linha J do leitor que a regra usou | 34/52 = 65.4% [54.0%-75.2%] | 28/31 = 90.3% [78.1%-96.1%] | 27/29 = 93.1% [81.2%-97.7%] |
| Linha J do leitor que a regra marcou misto_principal/arrendamento | 11/52 = 21.2% [13.4%-31.8%] | 10/31 = 32.3% [20.4%-47.0%] | 10/29 = 34.5% [21.9%-49.8%] |
| Linha J do leitor que a regra marcou positivo_excluido | 0/52 = 0.0% [0.0%-4.9%] | 0/31 = 0.0% [0.0%-8.0%] | 0/29 = 0.0% [0.0%-8.5%] |
| Linha J do leitor que a regra nem examinou | 7/52 = 13.5% [7.5%-23.1%] | 6/31 = 19.4% [10.4%-33.3%] | 6/29 = 20.7% [11.1%-35.3%] |
| Linha marcada pela regra (misto/arrendamento) que o leitor rotulou J | 11/11 = 100.0% [80.3%-100.0%] | 10/10 = 100.0% [78.7%-100.0%] | 10/10 = 100.0% [78.7%-100.0%] |
| Linha marcada pela regra (misto/arrendamento) que o leitor rotulou M | 0/11 = 0.0% [0.0%-19.7%] | 0/10 = 0.0% [0.0%-21.3%] | 0/10 = 0.0% [0.0%-21.3%] |
| Linha marcada pela regra (misto/arrendamento) que o leitor rotulou N | 0/11 = 0.0% [0.0%-19.7%] | 0/10 = 0.0% [0.0%-21.3%] | 0/10 = 0.0% [0.0%-21.3%] |
| Linha marcada pela regra (misto/arrendamento) que o leitor rotulou A | 0/11 = 0.0% [0.0%-19.7%] | 0/10 = 0.0% [0.0%-21.3%] | 0/10 = 0.0% [0.0%-21.3%] |

### Documentos: jp da regra x total do leitor

| Medida | documentos | empresas |
|---|---|---|
| Dentro de ±5% do total do leitor (inclui ambos zero) | 44/60 = 73.3% [63.1%-81.6%] | 43/58 = 74.1% [63.8%-82.4%] |
| Dentro de ±20% (inclui ambos zero) | 47/60 = 78.3% [68.5%-85.8%] | 46/58 = 79.3% [69.4%-86.7%] |
| Dentro de ±5%, só documentos com algum valor (regra ou leitor > 0) | 21/37 = 56.8% [43.4%-69.2%] | 20/35 = 57.1% [43.4%-69.9%] |
| Dentro de ±20%, só documentos com algum valor | 24/37 = 64.9% [51.3%-76.4%] | 23/35 = 65.7% [51.8%-77.4%] |
| Falso 'ausente': regra sem juros e leitor com J (sobre os docs sem juros na regra) | 3/25 = 12.0% [4.9%-26.5%] | 3/25 = 12.0% [4.9%-26.5%] |
| Regra achou linhas e o leitor não achou J (sobre os docs com juros na regra) | 7/35 = 20.0% [11.2%-33.1%] | 7/34 = 20.6% [11.6%-33.9%] |
| Leitor com J e regra sem juros (sobre os docs com J do leitor) | 3/31 = 9.7% [3.9%-21.9%] | 3/29 = 10.3% [4.2%-23.2%] |

Por estrato da amostra (sem ponderar):

| Estrato | docs | ±5% | ±20% | falso ausente | regra achou, leitor não |
|---|---|---|---|---|---|
| S1 | 25 | 19/25 = 76.0% [59.9%-87.0%] | 19/25 = 76.0% [59.9%-87.0%] | 0 | 7 |
| S2 | 25 | 22/25 = 88.0% [73.5%-95.1%] | 22/25 = 88.0% [73.5%-95.1%] | 3 | 0 |
| S3 | 10 | 3/10 = 30.0% [12.7%-55.8%] | 6/10 = 60.0% [35.2%-80.6%] | 0 | 0 |

### Versão ponderada pela população (pesos = tamanho do estrato / amostra)

Intervalo de Wilson 90% com n efetivo de Kish; os pesos somam o tamanho estimado da população do grupo.

| Medida | estimativa ponderada |
|---|---|
| Dentro de ±5% | 62.6% [47.8%-75.5%] (n efetivo 30.4; população est. 4000) |
| Dentro de ±20% | 67.0% [52.2%-79.2%] (n efetivo 30.4; população est. 4000) |
| Regra sem juros e leitor com J (sobre todos os docs) | 0.9% [0.1%-9.8%] (n efetivo 30.4; população est. 4000) |
| Regra achou linhas e leitor sem J (sobre todos os docs) | 21.2% [11.7%-35.5%] (n efetivo 30.4; população est. 4000) |
| Falso 'ausente' entre os docs sem juros na regra | 10.4% [2.8%-31.7%] (n efetivo 12.9; população est. 352) |
| Leitor sem J entre os docs com juros na regra | 23.3% [12.6%-39.1%] (n efetivo 25.8; população est. 3648) |

### Efeito no insumo de cobertura do J5 (juros pagos do documento)

Mudança 'material' = diferença de mais de 20% no total de juros pagos, ou a regra sem juros e o leitor com (cobertura indefinida na regra) ou o contrário. EBIT não entra. No TTM, o ITR é acumulado do ano + exercício anterior - acumulado do ano anterior: o erro de um documento chega ao TTM só em parte.

| Classe | documentos | ponderado |
|---|---|---|
| ambos zero | 23/60 = 38.3% [28.7%-48.9%] | 10.8% [4.6%-23.5%] (n efetivo 30.4; população est. 4000) |
| igual (±5%) | 21/60 = 35.0% [25.7%-45.6%] | 51.8% [37.4%-65.9%] (n efetivo 30.4; população est. 4000) |
| moderada (5-20%) | 3/60 = 5.0% [2.0%-11.9%] | 4.4% [1.2%-15.1%] (n efetivo 30.4; população est. 4000) |
| material (>20%) | 4/60 = 6.7% [3.0%-14.0%] | 13.7% [6.4%-27.0%] (n efetivo 30.4; população est. 4000) |
| material: regra sem juros, leitor com | 3/60 = 5.0% [2.0%-11.9%] | 0.9% [0.1%-9.8%] (n efetivo 30.4; população est. 4000) |
| material: regra com juros, leitor sem | 6/60 = 10.0% [5.3%-18.2%] | 18.3% [9.5%-32.2%] (n efetivo 30.4; população est. 4000) |
| **material (soma das três últimas)** | 13/60 = 21.7% [14.2%-31.5%] | 33.0% [20.8%-47.8%] (n efetivo 30.4; população est. 4000) |

Entre os materiais, a regra subestima os juros (cobertura superestimada) em 7 de 13 documentos.

## DFP + ITR

Documentos: 120; empresas: 99; linhas rotuladas: 4782 (das quais 0 são filhas de uma linha J e ficam fora das taxas de linha).

### Linhas: regra x leitor

| Regra \ Leitor | J | M | A | N | total |
|---|---|---|---|---|---|
| usada | 72 | 5 | 12 | 0 | 89 |
| misto_principal | 0 | 3 | 0 | 0 | 3 |
| arrendamento | 18 | 0 | 0 | 0 | 18 |
| positivo_excluido | 1 | 0 | 0 | 0 | 1 |
| nao_candidata | 15 | 6 | 7 | 4643 | 4671 |
| total | 106 | 14 | 19 | 4643 | 4782 |

Taxas por linha (Wilson 90%); denominadores em linhas, em documentos e em empresas:

| Taxa | linhas | documentos | empresas |
|---|---|---|---|
| Precisão: linha usada pela regra que o leitor rotulou J | 72/89 = 80.9% [73.2%-86.8%] | 58/69 = 84.1% [75.5%-90.0%] | 52/62 = 83.9% [74.8%-90.1%] |
| Linha usada pela regra que o leitor rotulou M | 5/89 = 5.6% [2.8%-11.1%] | 5/69 = 7.2% [3.6%-14.1%] | 5/62 = 8.1% [4.0%-15.7%] |
| Linha usada pela regra que o leitor rotulou A | 12/89 = 13.5% [8.6%-20.5%] | 11/69 = 15.9% [10.0%-24.5%] | 10/62 = 16.1% [9.9%-25.2%] |
| Linha usada pela regra que o leitor rotulou N | 0/89 = 0.0% [0.0%-3.0%] | 0/69 = 0.0% [0.0%-3.8%] | 0/62 = 0.0% [0.0%-4.2%] |
| Cobertura: linha J do leitor que a regra usou | 72/106 = 67.9% [60.1%-74.9%] | 58/68 = 85.3% [76.9%-91.0%] | 52/58 = 89.7% [81.2%-94.6%] |
| Linha J do leitor que a regra marcou misto_principal/arrendamento | 18/106 = 17.0% [11.8%-23.8%] | 17/68 = 25.0% [17.4%-34.5%] | 16/58 = 27.6% [19.1%-38.1%] |
| Linha J do leitor que a regra marcou positivo_excluido | 1/106 = 0.9% [0.2%-4.1%] | 1/68 = 1.5% [0.3%-6.3%] | 1/58 = 1.7% [0.4%-7.4%] |
| Linha J do leitor que a regra nem examinou | 15/106 = 14.2% [9.5%-20.6%] | 13/68 = 19.1% [12.5%-28.1%] | 11/58 = 19.0% [12.0%-28.7%] |
| Linha marcada pela regra (misto/arrendamento) que o leitor rotulou J | 18/21 = 85.7% [69.1%-94.1%] | 17/20 = 85.0% [67.8%-93.8%] | 16/19 = 84.2% [66.4%-93.5%] |
| Linha marcada pela regra (misto/arrendamento) que o leitor rotulou M | 3/21 = 14.3% [5.9%-30.9%] | 3/20 = 15.0% [6.2%-32.2%] | 3/19 = 15.8% [6.5%-33.6%] |
| Linha marcada pela regra (misto/arrendamento) que o leitor rotulou N | 0/21 = 0.0% [0.0%-11.4%] | 0/20 = 0.0% [0.0%-11.9%] | 0/19 = 0.0% [0.0%-12.5%] |
| Linha marcada pela regra (misto/arrendamento) que o leitor rotulou A | 0/21 = 0.0% [0.0%-11.4%] | 0/20 = 0.0% [0.0%-11.9%] | 0/19 = 0.0% [0.0%-12.5%] |

### Documentos: jp da regra x total do leitor

| Medida | documentos | empresas |
|---|---|---|
| Dentro de ±5% do total do leitor (inclui ambos zero) | 87/120 = 72.5% [65.4%-78.7%] | 73/99 = 73.7% [65.9%-80.3%] |
| Dentro de ±20% (inclui ambos zero) | 92/120 = 76.7% [69.8%-82.4%] | 77/99 = 77.8% [70.2%-83.9%] |
| Dentro de ±5%, só documentos com algum valor (regra ou leitor > 0) | 44/77 = 57.1% [47.8%-66.0%] | 40/66 = 60.6% [50.5%-69.9%] |
| Dentro de ±20%, só documentos com algum valor | 49/77 = 63.6% [54.3%-72.0%] | 44/66 = 66.7% [56.6%-75.4%] |
| Falso 'ausente': regra sem juros e leitor com J (sobre os docs sem juros na regra) | 9/51 = 17.6% [10.6%-28.0%] | 7/41 = 17.1% [9.5%-28.7%] |
| Regra achou linhas e o leitor não achou J (sobre os docs com juros na regra) | 12/69 = 17.4% [11.2%-26.1%] | 11/62 = 17.7% [11.2%-27.0%] |
| Leitor com J e regra sem juros (sobre os docs com J do leitor) | 9/66 = 13.6% [8.1%-22.0%] | 7/56 = 12.5% [6.9%-21.5%] |

Por estrato da amostra (sem ponderar):

| Estrato | docs | ±5% | ±20% | falso ausente | regra achou, leitor não |
|---|---|---|---|---|---|
| S1 | 50 | 38/50 = 76.0% [64.9%-84.4%] | 38/50 = 76.0% [64.9%-84.4%] | 0 | 12 |
| S2 | 50 | 41/50 = 82.0% [71.5%-89.2%] | 41/50 = 82.0% [71.5%-89.2%] | 9 | 0 |
| S3 | 20 | 8/20 = 40.0% [24.2%-58.1%] | 13/20 = 65.0% [46.7%-79.8%] | 0 | 0 |

### Versão ponderada pela população (pesos = tamanho do estrato / amostra)

Intervalo de Wilson 90% com n efetivo de Kish; os pesos somam o tamanho estimado da população do grupo.

| Medida | estimativa ponderada |
|---|---|
| Dentro de ±5% | 63.6% [51.9%-73.9%] (n efetivo 49.5; população est. 5394) |
| Dentro de ±20% | 67.9% [56.3%-77.7%] (n efetivo 49.5; população est. 5394) |
| Regra sem juros e leitor com J (sobre todos os docs) | 1.2% [0.2%-7.3%] (n efetivo 49.5; população est. 5394) |
| Regra achou linhas e leitor sem J (sobre todos os docs) | 20.6% [12.8%-31.4%] (n efetivo 49.5; população est. 5394) |
| Falso 'ausente' entre os docs sem juros na regra | 12.9% [5.1%-29.0%] (n efetivo 21.6; população est. 497) |
| Leitor sem J entre os docs com juros na regra | 22.7% [13.9%-34.8%] (n efetivo 41.6; população est. 4897) |

### Efeito no insumo de cobertura do J5 (juros pagos do documento)

Mudança 'material' = diferença de mais de 20% no total de juros pagos, ou a regra sem juros e o leitor com (cobertura indefinida na regra) ou o contrário. EBIT não entra. No TTM, o ITR é acumulado do ano + exercício anterior - acumulado do ano anterior: o erro de um documento chega ao TTM só em parte.

| Classe | documentos | ponderado |
|---|---|---|
| ambos zero | 43/120 = 35.8% [29.0%-43.3%] | 10.2% [5.1%-19.5%] (n efetivo 49.5; população est. 5394) |
| igual (±5%) | 44/120 = 36.7% [29.8%-44.1%] | 53.4% [41.9%-64.6%] (n efetivo 49.5; população est. 5394) |
| moderada (5-20%) | 5/120 = 4.2% [2.0%-8.3%] | 4.3% [1.5%-11.9%] (n efetivo 49.5; população est. 5394) |
| material (>20%) | 8/120 = 6.7% [3.8%-11.4%] | 12.5% [6.6%-22.2%] (n efetivo 49.5; população est. 5394) |
| material: regra sem juros, leitor com | 9/120 = 7.5% [4.4%-12.5%] | 1.2% [0.2%-7.3%] (n efetivo 49.5; população est. 5394) |
| material: regra com juros, leitor sem | 11/120 = 9.2% [5.7%-14.4%] | 18.4% [11.1%-29.0%] (n efetivo 49.5; população est. 5394) |
| **material (soma das três últimas)** | 28/120 = 23.3% [17.6%-30.2%] | 32.1% [22.3%-43.7%] (n efetivo 49.5; população est. 5394) |

Entre os materiais, a regra subestima os juros (cobertura superestimada) em 16 de 28 documentos.

## Divergências linha a linha

Linhas fora das filhas de J. Tipos: **regra usou, leitor não J**; **leitor J, regra não usou**; **leitor M ou A** (listadas à parte).

| ID | Doc | Data | Código | Descrição | Valor | Regra | Leitor | Motivo do leitor |
|---|---|---|---|---|---|---|---|---|
| 09db6 | DFP | 2018-12-31 | 6.03.04 | Amortização de Encargos Financeiros | -116273 | nao_candidata | J | amortizacao de encargos financeiros da divida = juros pagos em caixa no financiamento |
| 172a6 | DFP | 2022-12-31 | 6.01.02.14 | Juros pagos | -42727 | usada | A | 'Juros pagos' sem dizer de que divida |
| 1afe4 | ITR | 2020-06-30 | 6.03.08 | Pagamento de juros sobre arrendamento mercantil | -96355 | arrendamento | J | pagamento de juros sobre arrendamento mercantil |
| 1c609 | DFP | 2025-12-31 | 6.01.03.01 | Juros Pagos | -198614 | usada | A | 'Juros Pagos' sem dizer de que divida |
| 1f6c0 | DFP | 2017-12-31 | 6.01.01.11 | Amortização de Encargos Empréstimos e Financiamentos | -55674 | nao_candidata | J | amortizacao (pagamento) de encargos de emprestimos e financiamentos, ajuste negativo = juros pagos em caixa |
| 233ab | ITR | 2023-03-31 | 6.03.06 | Pagamentos de Juros - Arrendamento Mercantil | -117000 | arrendamento | J | pagamentos de juros de arrendamento mercantil |
| 2d667 | DFP | 2019-12-31 | 6.01.02.12 | Liquidação de Juros sobre Empréstimos e Debêntures | -1.08573e+06 | nao_candidata | J | liquidacao (pagamento) de juros sobre emprestimos e debentures |
| 2d667 | DFP | 2019-12-31 | 6.01.02.14 | Juros sobre arrendamento direito de uso imóveis | -175961 | nao_candidata | J | juros sobre arrendamento de direito de uso, saida de caixa negativa em variacoes |
| 31d89 | DFP | 2025-12-31 | 6.03.11 | Pagamento por aquisição de empresas (juros) | 0 | usada | A | juros sobre pagamento por aquisicao de empresas; nao e divida financeira classica (valor 0) |
| 370d3 | DFP | 2023-12-31 | 6.01.03.02 | Pagamento de juros sobre passivo de arrendamento | -15895 | arrendamento | J | pagamento de juros sobre passivo de arrendamento |
| 3d574 | ITR | 2022-09-30 | 6.01.02.11 | Pagamento de juros sobre passivo de arrendamento | -1098 | arrendamento | J | pagamento de juros sobre passivo de arrendamento |
| 3fdff | DFP | 2022-12-31 | 6.03.04 | Amortização de empréstimos - juros | 0 | nao_candidata | J | amortizacao de emprestimos - juros, linha explicita de juros (valor 0) |
| 49107 | ITR | 2020-06-30 | 6.01.03.01 | Juros pagos | -48248 | usada | A | 'Juros pagos' sem dizer de que divida |
| 4c5e4 | ITR | 2026-06-30 | 6.03.05 | Pagamento de juros de arrendamento mercantil | -39940 | arrendamento | J | pagamento de juros de arrendamento mercantil |
| 5711b | ITR | 2023-09-30 | 6.01.02.14 | Juros pagos sobre arrendamentos | 0 | arrendamento | J | juros pagos sobre arrendamentos (valor 0) |
| 5711b | ITR | 2023-09-30 | 6.03.09 | Juros pagos sobre arrendamentos | -8289 | arrendamento | J | juros pagos sobre arrendamentos |
| 5aa83 | ITR | 2020-03-31 | 6.01.02.13 | Liquidação de juros sobre empréstimos e debêntures | -159985 | nao_candidata | J | liquidacao (pagamento) de juros sobre emprestimos e debentures |
| 5aa83 | ITR | 2020-03-31 | 6.01.02.15 | Juros sobre arrendamento de uso imóveis | -44514 | nao_candidata | J | juros sobre arrendamento de uso de imoveis, saida de caixa negativa em variacoes |
| 5f9fd | DFP | 2018-12-31 | 6.01.02.13 | Juros pagos | 0 | usada | A | 'Juros pagos' sem dizer de que (valor 0) |
| 5f9fd | DFP | 2018-12-31 | 6.01.03.01 | Juros pagos | -419 | usada | A | 'Juros pagos' sem dizer de que; balanco sem divida financeira |
| 60ae9 | DFP | 2024-12-31 | 6.01.03.02 | Juros Pagos | -121557 | usada | A | 'Juros Pagos' sem dizer de que divida |
| 6180a | DFP | 2020-12-31 | 6.03.05 | Pagamento de Juros Arrendamento Mercantil IFRS 16 | -22034 | arrendamento | J | pagamento de juros de arrendamento mercantil IFRS 16 |
| 629c8 | DFP | 2025-12-31 | 6.01.03.05 | Juros sobre arrendamentos | -7253 | nao_candidata | J | juros sobre arrendamentos, saida de caixa negativa em 6.01.03 |
| 6308a | ITR | 2024-06-30 | 6.01.03.01 | Juros pagos | -38229 | usada | A | 'Juros pagos' sem dizer de que divida |
| 631c3 | DFP | 2019-12-31 | 6.01.03.03 | Comissões e Encargos pagos sobre Empréstimos | -26732 | usada | M | comissoes e encargos pagos sobre emprestimos; mistura comissoes/taxas com encargos financeiros |
| 6de67 | DFP | 2025-12-31 | 6.01.03.05 | Pagamento de arrendamentos - juros | -186886 | arrendamento | J | pagamento de arrendamentos - juros |
| 7f1a1 | ITR | 2019-09-30 | 6.03.05 | Pagamento de juros de arrendamento mercantil | -145569 | arrendamento | J | pagamento de juros de arrendamento mercantil |
| 7f1a1 | ITR | 2019-09-30 | 6.03.07 | Pagamento de juros de certificado de recebíveis imobiliários | 0 | nao_candidata | J | pagamento de juros de certificado de recebiveis imobiliarios (valor 0) |
| 867d3 | DFP | 2023-12-31 | 6.01.03.06 | Pagamento de juros sobre arrendamentos | -124516 | arrendamento | J | pagamento de juros sobre arrendamentos |
| 8d312 | DFP | 2024-12-31 | 6.01.03.03 | Juros Pagos - Arrendamentos | -400361 | arrendamento | J | juros pagos de arrendamentos |
| 9f77d | DFP | 2022-12-31 | 6.01.03.02 | Juros de arrendamento mercantil pago | -1428 | arrendamento | J | juros de arrendamento mercantil pagos |
| a2fb1 | ITR | 2023-03-31 | 6.01.03.01 | Pagamento de juros sobre empréstimos, financiamentos, debêntures, parcelamentos e arrendamentos | -6545 | usada | M | pagamento de juros de emprestimos, debentures, parcelamentos e arrendamentos misturados |
| ab450 | ITR | 2021-06-30 | 6.01.02.14 | Juros pagos sobre arrendamentos | -70826 | arrendamento | J | juros pagos sobre arrendamentos |
| b1a5c | ITR | 2026-03-31 | 6.03.11 | Encargos contratuais Leasing IFRS 16 - Juros | -18060 | nao_candidata | J | encargos contratuais leasing IFRS 16 - juros |
| b7661 | ITR | 2022-03-31 | 6.01.03.04 | Encargos de passivo de arrendamentos pagos | -4653 | nao_candidata | J | encargos de passivo de arrendamentos pagos |
| ba81f | DFP | 2023-12-31 | 6.03.08 | Juros pagos sobre passivo de arrendamento | -1.34787e+06 | arrendamento | J | juros pagos sobre passivo de arrendamento |
| be69b | DFP | 2017-12-31 | 6.01.03.01 | Juros pagos | 0 | usada | A | 'Juros pagos' sem dizer de que divida (valor 0) |
| c3447 | DFP | 2023-12-31 | 6.03.09 | Pagamento de juros das debêntures e variação monetária | -1.89058e+06 | usada | M | pagamento de juros das debentures e variacao monetaria misturados |
| cbf9b | ITR | 2022-06-30 | 6.01.02.13 | Juros Pagos | -167342 | usada | A | 'Juros Pagos' sem dizer de que divida |
| d177a | ITR | 2021-06-30 | 6.01.02.15 | Encargos de Dívidas - Pagos | -1242 | nao_candidata | J | encargos de dividas pagos, juros da divida em caixa |
| db34b | ITR | 2023-06-30 | 6.01.03.02 | Juros de arrendamento mercantil pago | 0 | arrendamento | J | juros de arrendamento mercantil pagos (valor 0) |
| def8e | ITR | 2026-03-31 | 6.01.02.11 | Juros pagos | 0 | usada | A | 'Juros pagos' sem dizer de que (valor 0) |
| def8e | ITR | 2026-03-31 | 6.03.06 | Juros e variação cambial pagos | 0 | usada | M | juros e variacao cambial pagos misturados (valor 0) |
| e2531 | ITR | 2026-03-31 | 6.01.02.11 | Juros Pagos de Empréstimos, Financiamentos, Debêntures, Arrendamentos e Outros Credores | -627237 | usada | M | juros pagos de emprestimos, debentures, arrendamentos e outros credores misturados |
| e6b61 | DFP | 2022-12-31 | 6.03.11 | Juros sobre empréstimos,financiamentos e debêntures | -131017 | nao_candidata | J | juros sobre emprestimos, financiamentos e debentures pagos |
| e85ca | DFP | 2024-12-31 | 6.01.02.09 | Pagamento de juros de empréstimos e arrendamentos | 43 | positivo_excluido | J | pagamento de juros de emprestimos e arrendamentos (valor positivo +43) |
| e9878 | ITR | 2023-06-30 | 6.01.02.09 | Juros pagos sobre arrendamentos | -44537 | arrendamento | J | juros pagos sobre arrendamentos |
| eb3f4 | ITR | 2018-03-31 | 6.01.01.10 | Amortização de Encargos Empréstimos e Financiamentos | -9371 | nao_candidata | J | amortizacao (pagamento) de encargos de emprestimos e financiamentos, ajuste negativo = juros pagos em caixa |
| f426b | DFP | 2020-12-31 | 6.03.11 | Juros liquidados Debêntures / Bonds | -2.44041e+06 | nao_candidata | J | juros liquidados de debentures e bonds |
| f72a2 | ITR | 2023-03-31 | 6.01.03.02 | Juros de arrendamentos pagos | 0 | arrendamento | J | juros de arrendamentos pagos (valor 0) |
| fe666 | ITR | 2024-06-30 | 6.01.03.01 | Juros líquidos pagos | -402 | usada | A | 'Juros liquidos pagos' sem dizer de que, possivelmente liquido de juros recebidos; sem divida no balanco |

Total de divergências de linha: 51.

### Linhas M ou A do leitor em que a regra e o leitor concordam em não usar (informativo)

| ID | Código | Descrição | Valor | Regra | Leitor | Motivo |
|---|---|---|---|---|---|---|
| 1eee6 | 6.03.03 | Amortização de principal e juros de empréstimos | -61964 | nao_candidata | M | amortizacao de principal e juros de emprestimos numa linha |
| 3d574 | 6.03.10 | Capitalização de custos com empréstimos | -8782 | nao_candidata | A | capitalizacao de custos com emprestimos paga em financiamento; juros capitalizados ou custos de captacao, texto nao permite decidir |
| 41fd2 | 6.01.03.03 | Juros e var. cambiais e monet. s/ empréstimos, financiamentos, arrendamentos | -50274 | nao_candidata | M | juros e variacoes cambiais e monetarias pagos sobre emprestimos, financiamentos e arrendamentos misturados |
| 48c31 | 6.03.04 | Amortização de Principal e Juros sobre Empréstimos e Debêntures | -1.89906e+06 | nao_candidata | M | amortizacao de principal e juros sobre emprestimos e debentures numa linha |
| 6c33b | 6.03.04 | Amortização de Principal e Juros sobre Empréstimos e Debêntures | -6.40015e+06 | nao_candidata | M | amortizacao de principal e juros sobre emprestimos e debentures numa linha |
| 7a33c | 6.03.13 | Pagamento de juros sobre obrigações a pagar por aquisições de shopping | -1755 | nao_candidata | A | juros sobre obrigacoes a pagar por aquisicao de shopping; nao e emprestimo/debenture |
| 92196 | 6.03.20 | Pagamento de juros e principal sobre passivo de arrendamento | -27999 | misto_principal | M | pagamento de juros e principal sobre passivo de arrendamento numa linha |
| 9ee79 | 6.01.03.02 | Custos de empréstimos capitalizados pagos | 126119 | nao_candidata | A | custos de emprestimos capitalizados pagos, valor positivo; ajuste de juros capitalizados, nao e pagamento |
| b0a6f | 6.03.10 | Capitalização de custos com empréstimos | -18580 | nao_candidata | A | capitalizacao de custos com emprestimos paga em financiamento; juros capitalizados ou custos de captacao, texto nao permite decidir |
| b8db0 | 6.03.05 | Pagamento do principal e juros de arrendamentos | -519321 | misto_principal | M | pagamento do principal e juros de arrendamentos numa linha |
| d5b28 | 6.03.07 | Pagamentos de encargos de dívidas líquido de derivativos | -372518 | nao_candidata | M | pagamentos de encargos de dividas liquido de derivativos; juros misturados com derivativos |
| dafdf | 6.01.02.11 | Juros da Operação | -8633 | nao_candidata | A | 'Juros da Operacao' sem dizer de que operacao ou divida |
| e6265 | 6.03.02 | Pagamento de principal e juros sobre empréstimos e financiamentos | -3855 | misto_principal | M | pagamento de principal e juros sobre emprestimos e financiamentos numa linha |
| f18a5 | 6.01.02.07 | Juros pagos sobre emprés. e financ., arrends., debê. e risco sac. a pagar - montadoras | -4.5539e+06 | nao_candidata | M | juros pagos de emprestimos, arrendamentos, debentures e risco sacado a pagar montadoras misturados |
| f72a2 | 6.01.03.05 | Remunerações pagas às debentures participativas | 0 | nao_candidata | A | remuneracao de debentures participativas; nao e juros de divida financeira classica (valor 0) |
| f9a15 | 6.03.10 | Pagamento de juros sobre obrigações a pagar por aquisições de shopping | -1370 | nao_candidata | A | juros sobre obrigacoes a pagar por aquisicao de shopping; nao e emprestimo/debenture |

## Divergências por documento (mais de 5% de diferença entre jp da regra e total do leitor)

| ID | Doc | Data | Estrato | jp regra | n linhas regra | total leitor | classe J5 | notas do leitor |
|---|---|---|---|---|---|---|---|---|
| 09db6 | DFP | 2018-12-31 | S2 | 0 | 0 | 116273 | aparece | Divida no balanco; juros pagos como 'Amortizacao de Encargos Financeiros' em 6.03.04. |
| 172a6 | DFP | 2022-12-31 | S1 | 42727 | 1 | 0 | some | Linha 6.01.02.14 'Juros pagos' 42727 rotulada A (nao diz de que); provavel juros de emprestimos. Se J, total=42727. |
| 1afe4 | ITR | 2020-06-30 | S3 | 485 | 1 | 96840 | material_20 | Inclui juros de arrendamento mercantil (96355) mais juros de emprestimos (485). |
| 1c609 | DFP | 2025-12-31 | S1 | 198614 | 1 | 0 | some | Linha 6.01.03.01 'Juros Pagos' 198614 rotulada A (nao diz de que); provavel juros de debentures e arrendamento (divida de ~1,6 bi). Se J, total=198614. Pagamento de arrendamento (62526) tratado como N. |
| 1f6c0 | DFP | 2017-12-31 | S2 | 0 | 0 | 55674 | aparece | Juros pagos aparecem como 'Amortizacao de Encargos Emprestimos e Financiamentos' (-55674) dentro dos ajustes de 6.01.01 (reversao dos juros provisionados); tratado como J. Valor negativo de ajuste. |
| 233ab | ITR | 2023-03-31 | S3 | 321000 | 1 | 438000 | material_20 | Inclui juros de arrendamento mercantil (117000) mais juros da divida (321000). Despesas financeiras 3.06.02 = 0 no contexto. |
| 2d667 | DFP | 2019-12-31 | S2 | 0 | 0 | 1261689 | aparece | Inclui juros de arrendamento de direito de uso de imoveis (175961, linha em 6.01.02 sem a palavra pago, negativa; confianca moderada) e liquidacao de juros de emprestimos e debentures (1085728). |
| 49107 | ITR | 2020-06-30 | S1 | 48248 | 1 | 0 | some | Linha 6.01.03.01 'Juros pagos' 48248 rotulada A (nao diz de que; divida de 3,9 bi com emprestimos, debentures e CRI). Se J, total=48248. Juros sobre passivo de arrendamento (43485) sao nao-caixa; amortizacao do passivo de arrendamento 66006 (N). |
| 4c5e4 | ITR | 2026-06-30 | S3 | 38241 | 1 | 78181 | material_20 | Inclui juros de arrendamento mercantil (39940) mais juros de financiamento (38241). |
| 5711b | ITR | 2023-09-30 | S3 | 58112 | 2 | 66401 | moderada_5_20 | Inclui juros de arrendamento (8289). Linhas 6.01.02.13 e 6.01.02.14 de juros pagos valem 0 (juros estao em 6.03). |
| 5aa83 | ITR | 2020-03-31 | S2 | 0 | 0 | 204499 | aparece | Inclui juros de arrendamento de imoveis (44514, linha em 6.01.02 sem a palavra pago, negativa; confianca moderada) e liquidacao de juros de emprestimos e debentures (159985). |
| 5f9fd | DFP | 2018-12-31 | S1 | 419 | 2 | 0 | some | Duas linhas 'Juros pagos' (0 em 6.01.02.13 e 419 em 6.01.03.01) rotuladas A (nao dizem de que); balanco sem divida financeira, entao podem ser juros de outras obrigacoes. Se J, total=419. |
| 60ae9 | DFP | 2024-12-31 | S1 | 121557 | 1 | 0 | some | Linha 6.01.03.02 'Juros Pagos' 121557 rotulada A (nao diz de que; divida de 1,18 bi no balanco, provavelmente emprestimos). Se J, total=121557. Pagamento de emprestimos em 6.03.02 (400478) tratado como principal (N). |
| 6180a | DFP | 2020-12-31 | S3 | 208495 | 1 | 230529 | moderada_5_20 | Inclui juros de arrendamento IFRS 16 (22034) mais encargos de emprestimos (208495). |
| 6308a | ITR | 2024-06-30 | S1 | 38229 | 1 | 0 | some | Linha 6.01.03.01 'Juros pagos' 38229 rotulada A (nao diz de que; divida de 1,08 bi). Se J, total=38229. Pagamento de emprestimos em 6.03.01 (principal, N). |
| 631c3 | DFP | 2019-12-31 | S1 | 126714 | 2 | 99982 | material_20 | Linha 6.01.03.03 comissoes e encargos pagos sobre emprestimos (26732) rotulada M (mistura comissoes com encargos), fora do total. Juros sobre arrendamentos em 6.01.01.16 sao nao-caixa; liquidacao de arrendamentos 39028 em N. |
| 6de67 | DFP | 2025-12-31 | S3 | 227999 | 2 | 414885 | material_20 | Inclui juros de arrendamentos (186886) e juros de emprestimos (227999). Linha de juros de debentures vale 0. Pagamento de arrendamento mercantil em 6.03.03 (304619) tratado como principal (N). |
| 7f1a1 | ITR | 2019-09-30 | S3 | 587677 | 1 | 733246 | moderada_5_20 | Inclui juros de arrendamento mercantil (145569) e juros de emprestimos/debentures (587677). Juros de CRI valem 0. |
| 867d3 | DFP | 2023-12-31 | S3 | 1067731 | 1 | 1192247 | moderada_5_20 | Inclui juros de arrendamentos (124516). Pagamentos de liquidacao de derivativos (1487092 e 310870) tratados como N (texto nao fala de juros). Despesas financeiras do contexto iguais ao resultado financeiro. |
| 8d312 | DFP | 2024-12-31 | S3 | 373244 | 1 | 773605 | material_20 | Linha 6.01.03.01 'Juros Pagos' (373244) nao diz de que, mas ha linha irma 'Juros Pagos - Arrendamentos' separada, logo a primeira e a de emprestimos/debentures (inferencia). Inclui juros de arrendamento (400361). Pagamentos de arrendamentos em 6.03.05 (858682) tratados como principal (N). |
| a2fb1 | ITR | 2023-03-31 | S1 | 6545 | 1 | 0 | some | Linha 6.01.03.01 (6545) mistura juros de emprestimos, debentures, arrendamentos e parcelamentos (tributarios) -> M, nao entra no total. |
| ab450 | ITR | 2021-06-30 | S3 | 344986 | 1 | 415812 | moderada_5_20 | Inclui juros de arrendamentos (70826) e juros de emprestimos e debentures (344986). |
| ba81f | DFP | 2023-12-31 | S3 | 205507 | 1 | 1553377 | material_20 | Inclui juros de passivo de arrendamento (1347870) e juros de emprestimos (205507). |
| c3447 | DFP | 2023-12-31 | S1 | 1890575 | 2 | 0 | some | Pagamento de juros de emprestimos (6.01.02.12) existe mas vale 0. Pagamento de juros das debentures e variacao monetaria (1890575) -> M. Pagamento de passivos de arrendamentos (533734) tratado como principal (N); juros de arrendamento 143080 sao nao-caixa. |
| cbf9b | ITR | 2022-06-30 | S1 | 167342 | 1 | 0 | some | Linha 6.01.02.13 'Juros Pagos' 167342 rotulada A (bare em 6.01; divida de debentures de 3,0 bi, provavelmente juros de debentures). Se J, total=167342. Refinanciamento fiscal (REFIS) em 6.03.10 e N. |
| d177a | ITR | 2021-06-30 | S2 | 0 | 0 | 1242 | aparece | Encargos de dividas pagos em 6.01.02.15; amortizacoes e pagamento de debentures em 6.03 tratados como principal (N). |
| e2531 | ITR | 2026-03-31 | S1 | 627237 | 1 | 0 | some | Linha 6.01.02.11 (627237) paga juros de emprestimos, financiamentos, debentures, arrendamentos e 'outros credores' juntos: rotulada M por incluir 'outros credores' nao financeiros; provavelmente quase todo juros da divida. Se J, total=627237. Pagamento de principal em 6.03.01 (N). |
| e6b61 | DFP | 2022-12-31 | S2 | 0 | 0 | 131017 | aparece | Juros de emprestimos, financiamentos e debentures em 6.03.11. Obrigacoes com arrendamento mercantil (81815) tratadas como principal (N). |
| e85ca | DFP | 2024-12-31 | S2 | 0 | 0 | 43 | aparece | Linha 6.01.02.09 de juros de emprestimos e arrendamentos tem valor POSITIVO (+43), valor pequeno; total usa o valor absoluto. Divida minima (arrendamento). |
| e9878 | ITR | 2023-06-30 | S3 | 36053 | 1 | 80590 | material_20 | Inclui juros de arrendamentos (44537) e juros de financiamentos (36053). |
| eb3f4 | ITR | 2018-03-31 | S2 | 0 | 0 | 9371 | aparece | Juros pagos aparecem como 'Amortizacao de Encargos Emprestimos e Financiamentos' (-9371) dentro dos ajustes de 6.01.01 (reversao dos juros provisionados); tratado como J. |
| f426b | DFP | 2020-12-31 | S2 | 0 | 0 | 2440411 | aparece | Juros liquidados de debentures/bonds em 6.03.11; arrendamento mercantil (256042) tratado como principal (N); debentures (1941126) principal (N). Despesas de juros de arrendamento (23699) sao nao-caixa. |
| fe666 | ITR | 2024-06-30 | S1 | 402 | 1 | 0 | some | Sem divida financeira; linha 6.01.03.01 'Juros liquidos pagos' (402) rotulada A: nao diz se e liquido de juros recebidos nem de que obrigacao. Se J, total=402. |

## Notas do leitor sobre juros capitalizados ou de arrendamento

- 01300 (ITR 2022-03-31): Sem linha de juros; debentures no balanco (115650) e despesa financeira, juros possivelmente dentro de 'Emprestimos Pagos' (rotulado N, principal) ou em 6.02. Arrendamento Pago tratado como principal (N).
- 02b60 (DFP 2021-12-31): Apenas totais no DFC; divida (arrendamento) no balanco sem juros no DFC visivel.
- 151c8 (DFP 2021-12-31): Inclui juros de arrendamento mercantil financeiro (219574) e juros de emprestimos (783935), ambos em 6.01.03.
- 1afe4 (ITR 2020-06-30): Inclui juros de arrendamento mercantil (96355) mais juros de emprestimos (485).
- 1c609 (DFP 2025-12-31): Linha 6.01.03.01 'Juros Pagos' 198614 rotulada A (nao diz de que); provavel juros de debentures e arrendamento (divida de ~1,6 bi). Se J, total=198614. Pagamento de arrendamento (62526) tratado como N.
- 1eee6 (DFP 2024-12-31): Juros de emprestimos pagos em 6.01.03.02. Linha 6.03.03 mistura principal e juros (61964) -> M, nao entra no total. Juros apropriados de arrendamento concessao (28967) sao nao-caixa.
- 233ab (ITR 2023-03-31): Inclui juros de arrendamento mercantil (117000) mais juros da divida (321000). Despesas financeiras 3.06.02 = 0 no contexto.
- 276c9 (ITR 2018-09-30): Divida de 2,3 bi sem linha de juros no DFC; juros provavelmente dentro de 'Amortizacao de emprestimos' (N, texto nao diz) ou em 6.02. Pagamento de leasing financeiro (193979) tratado como principal (N); juros sobre leasing a pagar sao nao-caixa.
- 2be69 (ITR 2021-06-30): Divida so de arrendamento, pequena; sem juros no DFC.
- 2d667 (DFP 2019-12-31): Inclui juros de arrendamento de direito de uso de imoveis (175961, linha em 6.01.02 sem a palavra pago, negativa; confianca moderada) e liquidacao de juros de emprestimos e debentures (1085728).
- 313bf (ITR 2023-09-30): Apenas pagamentos de arrendamento sem juros separados; sem divida financeira alem do arrendamento.
- 31d89 (DFP 2025-12-31): Inclui juros de arrendamento (encargos financeiros 1441) mais juros de emprestimos (86492). Juros de aquisicao de empresas = 0. Liquidacao de derivativos de emprestimos (9772) tratada como N.
- 370d3 (DFP 2023-12-31): Inclui juros de arrendamento (15895) e juros de divida (398227). Linha de custo de emprestimos em 6.01.01.06 e liquida de juros capitalizados (capitalizacao existe). Juros resgatados de investimentos (456414) sao recebidos (N).
- 39d04 (DFP 2025-12-31): Valores do arquivo estao em escala diferente (milhoes x 1000), usado como no arquivo. Juros em 6.03.04 amortizacoes de juros de financiamentos; amortizacao de arrendamentos (52437000) tratada como principal (N).
- 3d574 (ITR 2022-09-30): Inclui juros de arrendamento (1098). Existe linha 6.03.10 'Capitalizacao de custos com emprestimos' (8782) em financiamento, rotulada A: juros capitalizados pagos, nao claro se juros ou custos; nao incluida no total. Juros sobre passivo de arrendamento incluidos.
- 3fdff (DFP 2022-12-31): Linha de juros de emprestimos (6.03.04) existe mas vale 0; divida e so arrendamento (juros de arrendamento nao aparecem separados; arrendamentos direito de uso pago 18696 tratado como N).
- 40baf (ITR 2022-03-31): Divida de 1,6 bi no balanco sem juros no DFC visivel; possivelmente em 6.02 (juros capitalizados em imoveis) ou dentro de amortizacao (N).
- 41fd2 (ITR 2022-03-31): Divida de 6,1 bi. Linha 6.01.03.03 (50274) paga juros e variacao cambial/monetaria sobre emprestimos, financiamentos e arrendamentos: M, nao entra no total. Pagamento de principal de emprestimos e arrendamentos em 6.03.05 (N).
- 425eb (ITR 2024-09-30): Juros de emprestimos pagos em 6.01.02.11 (dentro de variacoes). Sem juros de arrendamento separados (direito de uso 304 e N).
- 49107 (ITR 2020-06-30): Linha 6.01.03.01 'Juros pagos' 48248 rotulada A (nao diz de que; divida de 3,9 bi com emprestimos, debentures e CRI). Se J, total=48248. Juros sobre passivo de arrendamento (43485) sao nao-caixa; amortizacao do passivo de arrendamento 66006 (N).
- 4a01a (ITR 2024-03-31): Juros de emprestimos em 6.03.03; pagamentos de arrendamento (5190) tratados como principal (N).
- 4c5e4 (ITR 2026-06-30): Inclui juros de arrendamento mercantil (39940) mais juros de financiamento (38241).
- 56800 (DFP 2022-12-31): Apenas totais; divida (arrendamento) sem juros no DFC visivel.
- 5711b (ITR 2023-09-30): Inclui juros de arrendamento (8289). Linhas 6.01.02.13 e 6.01.02.14 de juros pagos valem 0 (juros estao em 6.03).
- 5aa83 (ITR 2020-03-31): Inclui juros de arrendamento de imoveis (44514, linha em 6.01.02 sem a palavra pago, negativa; confianca moderada) e liquidacao de juros de emprestimos e debentures (159985).
- 5cb4a (DFP 2022-12-31): Pagamentos de derivativos de divida (38621) tratados como N (texto nao menciona juros). Juros de arrendamentos em 6.01.01.10 sao nao-caixa.
- 6180a (DFP 2020-12-31): Inclui juros de arrendamento IFRS 16 (22034) mais encargos de emprestimos (208495).
- 629c8 (DFP 2025-12-31): Inclui juros sobre arrendamentos (7253, linha em 6.01.03 sem a palavra pago, negativa). Juros recebidos (471137) sao N.
- 631c3 (DFP 2019-12-31): Linha 6.01.03.03 comissoes e encargos pagos sobre emprestimos (26732) rotulada M (mistura comissoes com encargos), fora do total. Juros sobre arrendamentos em 6.01.01.16 sao nao-caixa; liquidacao de arrendamentos 39028 em N.
- 6de67 (DFP 2025-12-31): Inclui juros de arrendamentos (186886) e juros de emprestimos (227999). Linha de juros de debentures vale 0. Pagamento de arrendamento mercantil em 6.03.03 (304619) tratado como principal (N).
- 6ebfe (DFP 2023-12-31): Divida de 1,8 bi sem juros no DFC visivel; juros possivelmente dentro de amortizacao de emprestimos (N) ou em 6.02 (capitalizados em imoveis).
- 6f99a (DFP 2019-12-31): Divida de 305 mi sem juros no DFC visivel; juros possivelmente capitalizados (imoveis) ou em 6.02.
- 74ad1 (ITR 2022-03-31): Divida de 10,8 bi sem juros no DFC visivel; juros possivelmente dentro de pagamento de emprestimos (N) ou em 6.02. Juros de arrendamento em 6.01.01.12 sao nao-caixa.
- 7f1a1 (ITR 2019-09-30): Inclui juros de arrendamento mercantil (145569) e juros de emprestimos/debentures (587677). Juros de CRI valem 0.
- 817ac (ITR 2023-06-30): Linha 6.01.01.04 (ajuste, valor 0) tambem e de pagamento de juros. Divida de 1,0 bi, juros pagos muito baixos (provavel capitalizacao ou captacao recente). Contraprestacao de arrendamento (66968) tratada como N.
- 867d3 (DFP 2023-12-31): Inclui juros de arrendamentos (124516). Pagamentos de liquidacao de derivativos (1487092 e 310870) tratados como N (texto nao fala de juros). Despesas financeiras do contexto iguais ao resultado financeiro.
- 8d12f (ITR 2024-03-31): Juros em 6.01.03.01. Liquidacao de arrendamentos (2019) tratada como principal (N).
- 8d312 (DFP 2024-12-31): Linha 6.01.03.01 'Juros Pagos' (373244) nao diz de que, mas ha linha irma 'Juros Pagos - Arrendamentos' separada, logo a primeira e a de emprestimos/debentures (inferencia). Inclui juros de arrendamento (400361). Pagamentos de arrendamentos em 6.03.05 (858682) tratados como principal (N).
- 92196 (DFP 2024-12-31): Juros de emprestimos/CCI (188576) e de debentures (518176); linhas de pre-pagamento de juros valem 0. Linha 6.03.20 mistura juros e principal de arrendamento (27999) -> M, fora do total. Balanco sem divida listada mas ha pagamentos de juros.
- 94fac (DFP 2019-12-31): Divida de 8,4 bi no balanco sem juros no DFC visivel; juros possivelmente dentro de pagamentos de emprestimos (N) ou em 6.02. Pagamento de arrendamentos (1617677) tratado como principal (N). Juros sobre emprestimos, arrendamentos e outras (6.01.01.13) e nao-caixa.
- 9ee79 (ITR 2025-06-30): Juros capitalizados: 6.01.01.09 (-126119) e 6.01.03.02 (+126119, valor positivo em linha de juros, reclassificacao de custos de emprestimos capitalizados pagos); o pagamento de juros de 6.01.03.01 inclui os capitalizados, que seriam 126119 a menos no operacional liquido. Total usa o valor integral da linha J.
- 9f51a (DFP 2024-12-31): Juros de emprestimos e arrendamentos juntos em 6.03.03 (584), ambos tipos J. Despesa de juros liquida de aplicacoes.
- 9f77d (DFP 2022-12-31): Linha 6.01.03.01 'Juros pagos' (44683) distinta da linha irma de juros de arrendamento (1428), logo juros de financiamentos por inferencia. Pagamentos de hedge (441631) N.
- a2fb1 (ITR 2023-03-31): Linha 6.01.03.01 (6545) mistura juros de emprestimos, debentures, arrendamentos e parcelamentos (tributarios) -> M, nao entra no total.
- ab450 (ITR 2021-06-30): Inclui juros de arrendamentos (70826) e juros de emprestimos e debentures (344986).
- ab557 (DFP 2017-12-31): Juros de emprestimos e financiamentos em 6.01.03.03. Contraprestacao de arrendamento financeiro (8283) tratada como principal (N).
- b0a6f (ITR 2018-09-30): Linha 6.03.10 'Capitalizacao de custos com emprestimos' (18580) em financiamento, rotulada A: juros capitalizados pagos, nao claro se juros ou custos; nao incluida no total (juros capitalizados existem).
- b1a5c (ITR 2026-03-31): Inclui juros de leasing IFRS 16 (18060), juros de emprestimos (219618) e de debentures (276522).
- b7661 (ITR 2022-03-31): Inclui encargos de passivo de arrendamentos pagos (4653), encargos de emprestimos (77479) e de debentures (115772).
- b8db0 (DFP 2024-12-31): Linha 6.03.05 mistura principal e juros de arrendamentos (519321) -> M, fora do total. Juros com fornecedores (6.01.01.14) sao nao-caixa.
- ba81f (DFP 2023-12-31): Inclui juros de passivo de arrendamento (1347870) e juros de emprestimos (205507).
- bfc44 (DFP 2017-12-31): Divida de 4,7 bi sem juros no DFC visivel; juros possivelmente dentro de 'Amortizacao de Emprestimos' (N, texto nao menciona) ou em 6.02. Pagamento de leasing financeiro (219189) tratado como principal (N).
- c3447 (DFP 2023-12-31): Pagamento de juros de emprestimos (6.01.02.12) existe mas vale 0. Pagamento de juros das debentures e variacao monetaria (1890575) -> M. Pagamento de passivos de arrendamentos (533734) tratado como principal (N); juros de arrendamento 143080 sao nao-caixa.
- cfcfa (ITR 2020-06-30): Juros de emprestimos em 6.01.03.02; amortizacao de passivos de arrendamento (27983) tratada como principal (N).
- d1787 (ITR 2024-05-31): Juros de emprestimos em 6.01.02.09. Pagamentos de passivo de arrendamento (15783) tratados como principal (N); juros provisionados de arrendamento sao nao-caixa.
- db34b (ITR 2023-06-30): Linha 6.01.03.01 'Juros pagos' (24209) distinta da linha irma de juros de arrendamento (valor 0), logo juros de financiamentos por inferencia. Pagamento de hedge (131754) N.
- dea8c (DFP 2017-12-31): Juros de debentures (40784), financiamentos (646) e emprestimos (21701) em 6.03. Pagamento de leasing (9388) tratado como principal (N).
- def8e (ITR 2026-03-31): Divida so de arrendamento; linha 6.01.02.11 'Juros pagos' (valor 0) rotulada A por nao dizer de que; 6.03.06 'Juros e variacao cambial pagos' (0) e M. Arrendamentos mercantis (6317) tratados como N.
- e0c00 (DFP 2022-12-31): Divida so de arrendamento pequena; sem juros no DFC.
- e2531 (ITR 2026-03-31): Linha 6.01.02.11 (627237) paga juros de emprestimos, financiamentos, debentures, arrendamentos e 'outros credores' juntos: rotulada M por incluir 'outros credores' nao financeiros; provavelmente quase todo juros da divida. Se J, total=627237. Pagamento de principal em 6.03.01 (N).
- e4cda (DFP 2025-12-31): Holding sem divida financeira alem de arrendamento pequeno; sem juros no DFC.
- e6b61 (DFP 2022-12-31): Juros de emprestimos, financiamentos e debentures em 6.03.11. Obrigacoes com arrendamento mercantil (81815) tratadas como principal (N).
- e85ca (DFP 2024-12-31): Linha 6.01.02.09 de juros de emprestimos e arrendamentos tem valor POSITIVO (+43), valor pequeno; total usa o valor absoluto. Divida minima (arrendamento).
- e9878 (ITR 2023-06-30): Inclui juros de arrendamentos (44537) e juros de financiamentos (36053).
- f18a5 (DFP 2023-12-31): Linha 6.01.02.07 (4553899) paga juros de emprestimos, financiamentos, arrendamentos, debentures e risco sacado a pagar montadoras juntos: rotulada M por misturar tipos (risco sacado/montadoras), mas essencialmente juros da divida; se J, total=4553899. Amortizacao de principal em 6.03.06 (N).
- f426b (DFP 2020-12-31): Juros liquidados de debentures/bonds em 6.03.11; arrendamento mercantil (256042) tratado como principal (N); debentures (1941126) principal (N). Despesas de juros de arrendamento (23699) sao nao-caixa.
- f72a2 (ITR 2023-03-31): Valores do arquivo em escala diferente (milhoes x 1000), usado como no arquivo. Juros de arrendamentos pagos (6.01.03.02) vale 0. Remuneracoes pagas as debentures participativas vale 0 (A).
- fceb2 (ITR 2018-09-30): Juros liquidos de juros capitalizados (existem juros capitalizados, a linha J ja e liquida deles; 6.01.01.10 tambem liquida). Juros resgatados de investimentos (45053) sao recebidos (N).

## Consistência interna do leitor

Documentos em que o `total` do leitor difere da soma das linhas J (sem filhas de J): 0 de 120.

