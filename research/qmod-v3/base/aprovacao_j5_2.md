# Aprovação J5, rodada 2: juros pagos nos DFC, leitura às cegas

Gerado em 2026-11-03T05:47:40Z. Regra congelada: `cvm_financeiro.py` sha256 `d0a347409f707d5b7eb6d922886bb7895cf3ae8653b9ac3945c50fc2c96c2cff`; `regra_juros` sha256 `4ecb5f90121418bb13691007154039e41dcd67c21c7ffb9a9ab66f4fb5f617ca`. Rótulos selados: `dd205120bc22f812eccbbc4c5a0c23c5b2504d2167cda4e5abd2304d05c9acdf rotulos.json selado_em 2026-11-03T05:47:40Z`.
Nada aqui calcula retorno. Intervalos: Wilson 90%. Valores em R$ mil.

## Amostra e populações

Estratos disjuntos (S3 antes de S1 antes de S2). N = documentos do estrato na população do modelo; empresas = empresas distintas; a amostra tem uma empresa por estrato.

| Documento | Estrato | N docs | N empresas | n amostra | soma dos pesos |
|---|---|---|---|---|---|
| DFP | S1 | 1236 | 222 | 25 | 1236.0 |
| DFP | S2 | 79 | 27 | 20 | 79.0 |
| DFP | S3 | 79 | 16 | 10 | 79.0 |
| ITR | S1 | 3532 | 229 | 25 | 3532.0 |
| ITR | S2 | 259 | 41 | 25 | 259.0 |
| ITR | S3 | 209 | 22 | 10 | 209.0 |

Tamanhos nominais (sobrepostos) e funil da população: ver `aprov_j5_chave_2/chave.json` (`nominal`, `funil`).

## DFP

Documentos: 55; empresas: 54; linhas rotuladas: 2442 (das quais 0 são filhas de uma linha J e ficam fora das taxas de linha).

### Linhas: regra x leitor

| Regra \ Leitor | J | P | A | N | total |
|---|---|---|---|---|---|
| usada | 42 | 0 | 2 | 2 | 46 |
| misto_principal | 2 | 10 | 0 | 0 | 12 |
| positivo_excluido | 0 | 0 | 0 | 0 | 0 |
| nao_candidata | 3 | 0 | 2 | 2379 | 2384 |
| total | 47 | 10 | 4 | 2381 | 2442 |

Taxas por linha (Wilson 90%); denominadores em linhas, em documentos e em empresas:

| Taxa | linhas | documentos | empresas |
|---|---|---|---|
| Precisão: linha usada pela regra que o leitor rotulou J | 42/46 = 91.3% [82.0%-96.0%] | 31/32 = 96.9% [87.1%-99.3%] | 31/32 = 96.9% [87.1%-99.3%] |
| Linha usada pela regra que o leitor rotulou P | 0/46 = 0.0% [0.0%-5.6%] | 0/32 = 0.0% [0.0%-7.8%] | 0/32 = 0.0% [0.0%-7.8%] |
| Linha usada pela regra que o leitor rotulou A | 2/46 = 4.3% [1.4%-12.3%] | 2/32 = 6.2% [2.1%-17.2%] | 2/32 = 6.2% [2.1%-17.2%] |
| Linha usada pela regra que o leitor rotulou N | 2/46 = 4.3% [1.4%-12.3%] | 2/32 = 6.2% [2.1%-17.2%] | 2/32 = 6.2% [2.1%-17.2%] |
| Cobertura: linha J do leitor que a regra usou | 42/47 = 89.4% [79.7%-94.7%] | 31/35 = 88.6% [76.8%-94.8%] | 31/34 = 91.2% [79.9%-96.4%] |
| Linha J do leitor que a regra marcou misto_principal | 2/47 = 4.3% [1.4%-12.1%] | 1/35 = 2.9% [0.6%-11.8%] | 1/34 = 2.9% [0.7%-12.2%] |
| Linha J do leitor que a regra marcou positivo_excluido | 0/47 = 0.0% [0.0%-5.4%] | 0/35 = 0.0% [0.0%-7.2%] | 0/34 = 0.0% [0.0%-7.4%] |
| Linha J do leitor que a regra nem examinou | 3/47 = 6.4% [2.6%-14.9%] | 3/35 = 8.6% [3.5%-19.6%] | 3/34 = 8.8% [3.6%-20.1%] |
| Linha marcada pela regra (misto_principal) que o leitor rotulou J | 2/12 = 16.7% [5.7%-39.9%] | 1/10 = 10.0% [2.3%-34.8%] | 1/10 = 10.0% [2.3%-34.8%] |
| Linha marcada pela regra (misto_principal) que o leitor rotulou P | 10/12 = 83.3% [60.1%-94.3%] | 9/10 = 90.0% [65.2%-97.7%] | 9/10 = 90.0% [65.2%-97.7%] |
| Linha marcada pela regra (misto_principal) que o leitor rotulou N | 0/12 = 0.0% [0.0%-18.4%] | 0/10 = 0.0% [0.0%-21.3%] | 0/10 = 0.0% [0.0%-21.3%] |
| Linha marcada pela regra (misto_principal) que o leitor rotulou A | 0/12 = 0.0% [0.0%-18.4%] | 0/10 = 0.0% [0.0%-21.3%] | 0/10 = 0.0% [0.0%-21.3%] |

### Documentos: jp da regra x total do leitor

| Medida | documentos | empresas |
|---|---|---|
| Dentro de ±5% do total do leitor (inclui ambos zero) | 50/55 = 90.9% [82.5%-95.5%] | 50/54 = 92.6% [84.5%-96.6%] |
| Dentro de ±20% (inclui ambos zero) | 50/55 = 90.9% [82.5%-95.5%] | 50/54 = 92.6% [84.5%-96.6%] |
| Dentro de ±5%, só documentos com algum valor (regra ou leitor > 0) | 26/31 = 83.9% [70.4%-91.9%] | 26/30 = 86.7% [73.4%-93.9%] |
| Dentro de ±20%, só documentos com algum valor | 26/31 = 83.9% [70.4%-91.9%] | 26/30 = 86.7% [73.4%-93.9%] |
| Falso 'ausente': regra sem juros e leitor com J (sobre os docs sem juros na regra) | 3/23 = 13.0% [5.3%-28.5%] | 3/23 = 13.0% [5.3%-28.5%] |
| Regra achou linhas e o leitor não achou J (sobre os docs com juros na regra) | 5/32 = 15.6% [7.8%-28.8%] | 5/32 = 15.6% [7.8%-28.8%] |
| Leitor com J e regra sem juros (sobre os docs com J do leitor) | 3/30 = 10.0% [4.1%-22.6%] | 3/29 = 10.3% [4.2%-23.2%] |

Por estrato da amostra (sem ponderar):

| Estrato | docs | ±5% | ±20% | falso ausente | regra achou, leitor não |
|---|---|---|---|---|---|
| S1 | 25 | 23/25 = 92.0% [78.5%-97.3%] | 23/25 = 92.0% [78.5%-97.3%] | 0 | 4 |
| S2 | 20 | 18/20 = 90.0% [73.8%-96.6%] | 18/20 = 90.0% [73.8%-96.6%] | 2 | 0 |
| S3 | 10 | 9/10 = 90.0% [65.2%-97.7%] | 9/10 = 90.0% [65.2%-97.7%] | 1 | 1 |

### Versão ponderada pela população (pesos = tamanho do estrato / amostra)

Intervalo de Wilson 90% com n efetivo de Kish; os pesos somam o tamanho estimado da população do grupo.

| Medida | estimativa ponderada |
|---|---|
| Dentro de ±5% | 90.0% [75.7%-96.3%] (n efetivo 24.5; população est. 1394) |
| Dentro de ±20% | 90.0% [75.7%-96.3%] (n efetivo 24.5; população est. 1394) |
| Regra sem juros e leitor com J (sobre todos os docs) | 1.7% [0.2%-12.8%] (n efetivo 24.5; população est. 1394) |
| Regra achou linhas e leitor sem J (sobre todos os docs) | 11.1% [4.3%-25.5%] (n efetivo 24.5; população est. 1394) |
| Falso 'ausente' entre os docs sem juros na regra | 23.4% [10.5%-44.4%] (n efetivo 15.2; população est. 103) |
| Leitor sem J entre os docs com juros na regra | 11.9% [4.5%-28.0%] (n efetivo 21.2; população est. 1291) |

### Efeito no insumo de cobertura do J5 (juros pagos do documento)

Mudança 'material' = diferença de mais de 20% no total de juros pagos, ou a regra sem juros e o leitor com (cobertura indefinida na regra) ou o contrário. EBIT não entra. No TTM, o ITR é acumulado do ano + exercício anterior - acumulado do ano anterior: o erro de um documento chega ao TTM só em parte.

| Classe | documentos | ponderado |
|---|---|---|
| ambos zero | 24/55 = 43.6% [33.2%-54.7%] | 14.2% [6.2%-29.3%] (n efetivo 24.5; população est. 1394) |
| igual (±5%) | 26/55 = 47.3% [36.6%-58.2%] | 75.8% [59.5%-87.0%] (n efetivo 24.5; população est. 1394) |
| moderada (5-20%) | 0/55 = 0.0% [0.0%-4.7%] | 0.0% [0.0%-9.9%] (n efetivo 24.5; população est. 1394) |
| material (>20%) | 1/55 = 1.8% [0.4%-7.7%] | 5.7% [1.6%-18.7%] (n efetivo 24.5; população est. 1394) |
| material: regra sem juros, leitor com | 3/55 = 5.5% [2.2%-12.9%] | 1.7% [0.2%-12.8%] (n efetivo 24.5; população est. 1394) |
| material: regra com juros, leitor sem | 1/55 = 1.8% [0.4%-7.7%] | 2.6% [0.4%-14.1%] (n efetivo 24.5; população est. 1394) |
| **material (soma das três últimas)** | 5/55 = 9.1% [4.5%-17.5%] | 10.0% [3.7%-24.3%] (n efetivo 24.5; população est. 1394) |

Entre os materiais, a regra subestima os juros (cobertura superestimada) em 3 de 5 documentos.

## ITR

Documentos: 60; empresas: 55; linhas rotuladas: 2398 (das quais 0 são filhas de uma linha J e ficam fora das taxas de linha).

### Linhas: regra x leitor

| Regra \ Leitor | J | P | A | N | total |
|---|---|---|---|---|---|
| usada | 51 | 0 | 1 | 2 | 54 |
| misto_principal | 3 | 8 | 1 | 0 | 12 |
| positivo_excluido | 1 | 0 | 0 | 0 | 1 |
| nao_candidata | 3 | 0 | 2 | 2326 | 2331 |
| total | 58 | 8 | 4 | 2328 | 2398 |

Taxas por linha (Wilson 90%); denominadores em linhas, em documentos e em empresas:

| Taxa | linhas | documentos | empresas |
|---|---|---|---|
| Precisão: linha usada pela regra que o leitor rotulou J | 51/54 = 94.4% [86.9%-97.8%] | 32/33 = 97.0% [87.5%-99.3%] | 30/31 = 96.8% [86.8%-99.3%] |
| Linha usada pela regra que o leitor rotulou P | 0/54 = 0.0% [0.0%-4.8%] | 0/33 = 0.0% [0.0%-7.6%] | 0/31 = 0.0% [0.0%-8.0%] |
| Linha usada pela regra que o leitor rotulou A | 1/54 = 1.9% [0.4%-7.9%] | 1/33 = 3.0% [0.7%-12.5%] | 1/31 = 3.2% [0.7%-13.2%] |
| Linha usada pela regra que o leitor rotulou N | 2/54 = 3.7% [1.2%-10.6%] | 2/33 = 6.1% [2.0%-16.8%] | 2/31 = 6.5% [2.2%-17.7%] |
| Cobertura: linha J do leitor que a regra usou | 51/58 = 87.9% [79.2%-93.3%] | 32/37 = 86.5% [74.7%-93.3%] | 30/34 = 88.2% [76.2%-94.6%] |
| Linha J do leitor que a regra marcou misto_principal | 3/58 = 5.2% [2.1%-12.3%] | 2/37 = 5.4% [1.8%-15.1%] | 2/34 = 5.9% [2.0%-16.3%] |
| Linha J do leitor que a regra marcou positivo_excluido | 1/58 = 1.7% [0.4%-7.4%] | 1/37 = 2.7% [0.6%-11.2%] | 1/34 = 2.9% [0.7%-12.2%] |
| Linha J do leitor que a regra nem examinou | 3/58 = 5.2% [2.1%-12.3%] | 3/37 = 8.1% [3.3%-18.6%] | 3/34 = 8.8% [3.6%-20.1%] |
| Linha marcada pela regra (misto_principal) que o leitor rotulou J | 3/12 = 25.0% [10.5%-48.7%] | 2/10 = 20.0% [6.9%-45.9%] | 2/10 = 20.0% [6.9%-45.9%] |
| Linha marcada pela regra (misto_principal) que o leitor rotulou P | 8/12 = 66.7% [43.1%-84.1%] | 7/10 = 70.0% [44.2%-87.3%] | 7/10 = 70.0% [44.2%-87.3%] |
| Linha marcada pela regra (misto_principal) que o leitor rotulou N | 0/12 = 0.0% [0.0%-18.4%] | 0/10 = 0.0% [0.0%-21.3%] | 0/10 = 0.0% [0.0%-21.3%] |
| Linha marcada pela regra (misto_principal) que o leitor rotulou A | 1/12 = 8.3% [1.9%-30.1%] | 1/10 = 10.0% [2.3%-34.8%] | 1/10 = 10.0% [2.3%-34.8%] |

### Documentos: jp da regra x total do leitor

| Medida | documentos | empresas |
|---|---|---|
| Dentro de ±5% do total do leitor (inclui ambos zero) | 54/60 = 90.0% [81.8%-94.7%] | 50/55 = 90.9% [82.5%-95.5%] |
| Dentro de ±20% (inclui ambos zero) | 54/60 = 90.0% [81.8%-94.7%] | 50/55 = 90.9% [82.5%-95.5%] |
| Dentro de ±5%, só documentos com algum valor (regra ou leitor > 0) | 32/38 = 84.2% [72.3%-91.6%] | 30/35 = 85.7% [73.4%-92.9%] |
| Dentro de ±20%, só documentos com algum valor | 32/38 = 84.2% [72.3%-91.6%] | 30/35 = 85.7% [73.4%-92.9%] |
| Falso 'ausente': regra sem juros e leitor com J (sobre os docs sem juros na regra) | 5/27 = 18.5% [9.3%-33.5%] | 5/27 = 18.5% [9.3%-33.5%] |
| Regra achou linhas e o leitor não achou J (sobre os docs com juros na regra) | 1/33 = 3.0% [0.7%-12.5%] | 1/31 = 3.2% [0.7%-13.2%] |
| Leitor com J e regra sem juros (sobre os docs com J do leitor) | 5/37 = 13.5% [6.7%-25.3%] | 5/34 = 14.7% [7.3%-27.3%] |

Por estrato da amostra (sem ponderar):

| Estrato | docs | ±5% | ±20% | falso ausente | regra achou, leitor não |
|---|---|---|---|---|---|
| S1 | 25 | 24/25 = 96.0% [83.9%-99.1%] | 24/25 = 96.0% [83.9%-99.1%] | 0 | 1 |
| S2 | 25 | 21/25 = 84.0% [68.8%-92.6%] | 21/25 = 84.0% [68.8%-92.6%] | 4 | 0 |
| S3 | 10 | 9/10 = 90.0% [65.2%-97.7%] | 9/10 = 90.0% [65.2%-97.7%] | 1 | 0 |

### Versão ponderada pela população (pesos = tamanho do estrato / amostra)

Intervalo de Wilson 90% com n efetivo de Kish; os pesos somam o tamanho estimado da população do grupo.

| Medida | estimativa ponderada |
|---|---|
| Dentro de ±5% | 97.0% [84.5%-99.5%] (n efetivo 22.6; população est. 4000) |
| Dentro de ±20% | 97.0% [84.5%-99.5%] (n efetivo 22.6; população est. 4000) |
| Regra sem juros e leitor com J (sobre todos os docs) | 1.9% [0.2%-13.9%] (n efetivo 22.6; população est. 4000) |
| Regra achou linhas e leitor sem J (sobre todos os docs) | 1.0% [0.1%-12.4%] (n efetivo 22.6; população est. 4000) |
| Falso 'ausente' entre os docs sem juros na regra | 25.0% [10.8%-47.7%] (n efetivo 13.1; população est. 312) |
| Leitor sem J entre os docs com juros na regra | 1.1% [0.1%-14.1%] (n efetivo 19.4; população est. 3688) |

### Efeito no insumo de cobertura do J5 (juros pagos do documento)

Mudança 'material' = diferença de mais de 20% no total de juros pagos, ou a regra sem juros e o leitor com (cobertura indefinida na regra) ou o contrário. EBIT não entra. No TTM, o ITR é acumulado do ano + exercício anterior - acumulado do ano anterior: o erro de um documento chega ao TTM só em parte.

| Classe | documentos | ponderado |
|---|---|---|
| ambos zero | 22/60 = 36.7% [27.2%-47.3%] | 5.8% [1.6%-19.6%] (n efetivo 22.6; população est. 4000) |
| igual (±5%) | 32/60 = 53.3% [42.8%-63.6%] | 91.2% [76.5%-97.0%] (n efetivo 22.6; população est. 4000) |
| moderada (5-20%) | 0/60 = 0.0% [0.0%-4.3%] | 0.0% [0.0%-10.7%] (n efetivo 22.6; população est. 4000) |
| material (>20%) | 0/60 = 0.0% [0.0%-4.3%] | 0.0% [0.0%-10.7%] (n efetivo 22.6; população est. 4000) |
| material: regra sem juros, leitor com | 5/60 = 8.3% [4.1%-16.1%] | 1.9% [0.2%-13.9%] (n efetivo 22.6; população est. 4000) |
| material: regra com juros, leitor sem | 1/60 = 1.7% [0.4%-7.1%] | 1.0% [0.1%-12.4%] (n efetivo 22.6; população est. 4000) |
| **material (soma das três últimas)** | 6/60 = 10.0% [5.3%-18.2%] | 3.0% [0.5%-15.5%] (n efetivo 22.6; população est. 4000) |

Entre os materiais, a regra subestima os juros (cobertura superestimada) em 5 de 6 documentos.

## DFP + ITR

Documentos: 115; empresas: 89; linhas rotuladas: 4840 (das quais 0 são filhas de uma linha J e ficam fora das taxas de linha).

### Linhas: regra x leitor

| Regra \ Leitor | J | P | A | N | total |
|---|---|---|---|---|---|
| usada | 93 | 0 | 3 | 4 | 100 |
| misto_principal | 5 | 18 | 1 | 0 | 24 |
| positivo_excluido | 1 | 0 | 0 | 0 | 1 |
| nao_candidata | 6 | 0 | 4 | 4705 | 4715 |
| total | 105 | 18 | 8 | 4709 | 4840 |

Taxas por linha (Wilson 90%); denominadores em linhas, em documentos e em empresas:

| Taxa | linhas | documentos | empresas |
|---|---|---|---|
| Precisão: linha usada pela regra que o leitor rotulou J | 93/100 = 93.0% [87.6%-96.2%] | 63/65 = 96.9% [91.1%-99.0%] | 52/54 = 96.3% [89.4%-98.8%] |
| Linha usada pela regra que o leitor rotulou P | 0/100 = 0.0% [0.0%-2.6%] | 0/65 = 0.0% [0.0%-4.0%] | 0/54 = 0.0% [0.0%-4.8%] |
| Linha usada pela regra que o leitor rotulou A | 3/100 = 3.0% [1.2%-7.3%] | 3/65 = 4.6% [1.9%-11.0%] | 2/54 = 3.7% [1.2%-10.6%] |
| Linha usada pela regra que o leitor rotulou N | 4/100 = 4.0% [1.8%-8.6%] | 4/65 = 6.2% [2.8%-13.0%] | 4/54 = 7.4% [3.4%-15.5%] |
| Cobertura: linha J do leitor que a regra usou | 93/105 = 88.6% [82.5%-92.7%] | 63/72 = 87.5% [79.7%-92.6%] | 52/58 = 89.7% [81.2%-94.6%] |
| Linha J do leitor que a regra marcou misto_principal | 5/105 = 4.8% [2.3%-9.5%] | 3/72 = 4.2% [1.7%-10.0%] | 2/58 = 3.4% [1.1%-9.9%] |
| Linha J do leitor que a regra marcou positivo_excluido | 1/105 = 1.0% [0.2%-4.2%] | 1/72 = 1.4% [0.3%-6.0%] | 1/58 = 1.7% [0.4%-7.4%] |
| Linha J do leitor que a regra nem examinou | 6/105 = 5.7% [3.0%-10.7%] | 6/72 = 8.3% [4.4%-15.3%] | 5/58 = 8.6% [4.3%-16.7%] |
| Linha marcada pela regra (misto_principal) que o leitor rotulou J | 5/24 = 20.8% [10.5%-37.0%] | 3/20 = 15.0% [6.2%-32.2%] | 2/15 = 13.3% [4.5%-33.4%] |
| Linha marcada pela regra (misto_principal) que o leitor rotulou P | 18/24 = 75.0% [58.5%-86.5%] | 16/20 = 80.0% [62.2%-90.7%] | 12/15 = 80.0% [59.1%-91.7%] |
| Linha marcada pela regra (misto_principal) que o leitor rotulou N | 0/24 = 0.0% [0.0%-10.1%] | 0/20 = 0.0% [0.0%-11.9%] | 0/15 = 0.0% [0.0%-15.3%] |
| Linha marcada pela regra (misto_principal) que o leitor rotulou A | 1/24 = 4.2% [0.9%-16.7%] | 1/20 = 5.0% [1.1%-19.6%] | 1/15 = 6.7% [1.5%-25.1%] |

### Documentos: jp da regra x total do leitor

| Medida | documentos | empresas |
|---|---|---|
| Dentro de ±5% do total do leitor (inclui ambos zero) | 104/115 = 90.4% [85.0%-94.1%] | 81/89 = 91.0% [84.7%-94.9%] |
| Dentro de ±20% (inclui ambos zero) | 104/115 = 90.4% [85.0%-94.1%] | 81/89 = 91.0% [84.7%-94.9%] |
| Dentro de ±5%, só documentos com algum valor (regra ou leitor > 0) | 58/69 = 84.1% [75.5%-90.0%] | 47/55 = 85.5% [76.0%-91.6%] |
| Dentro de ±20%, só documentos com algum valor | 58/69 = 84.1% [75.5%-90.0%] | 47/55 = 85.5% [76.0%-91.6%] |
| Falso 'ausente': regra sem juros e leitor com J (sobre os docs sem juros na regra) | 8/50 = 16.0% [9.3%-26.2%] | 6/38 = 15.8% [8.4%-27.7%] |
| Regra achou linhas e o leitor não achou J (sobre os docs com juros na regra) | 6/65 = 9.2% [4.8%-16.9%] | 6/54 = 11.1% [5.9%-20.1%] |
| Leitor com J e regra sem juros (sobre os docs com J do leitor) | 8/67 = 11.9% [6.9%-20.0%] | 6/53 = 11.3% [6.0%-20.4%] |

Por estrato da amostra (sem ponderar):

| Estrato | docs | ±5% | ±20% | falso ausente | regra achou, leitor não |
|---|---|---|---|---|---|
| S1 | 50 | 47/50 = 94.0% [85.9%-97.6%] | 47/50 = 94.0% [85.9%-97.6%] | 0 | 5 |
| S2 | 45 | 39/45 = 86.7% [76.2%-92.9%] | 39/45 = 86.7% [76.2%-92.9%] | 6 | 0 |
| S3 | 20 | 18/20 = 90.0% [73.8%-96.6%] | 18/20 = 90.0% [73.8%-96.6%] | 2 | 1 |

### Versão ponderada pela população (pesos = tamanho do estrato / amostra)

Intervalo de Wilson 90% com n efetivo de Kish; os pesos somam o tamanho estimado da população do grupo.

| Medida | estimativa ponderada |
|---|---|
| Dentro de ±5% | 95.2% [85.7%-98.5%] (n efetivo 37.0; população est. 5394) |
| Dentro de ±20% | 95.2% [85.7%-98.5%] (n efetivo 37.0; população est. 5394) |
| Regra sem juros e leitor com J (sobre todos os docs) | 1.9% [0.3%-10.0%] (n efetivo 37.0; população est. 5394) |
| Regra achou linhas e leitor sem J (sobre todos os docs) | 3.6% [1.0%-12.6%] (n efetivo 37.0; população est. 5394) |
| Falso 'ausente' entre os docs sem juros na regra | 24.6% [12.7%-42.2%] (n efetivo 21.2; população est. 415) |
| Leitor sem J entre os docs com juros na regra | 3.9% [1.0%-14.1%] (n efetivo 31.8; população est. 4979) |

### Efeito no insumo de cobertura do J5 (juros pagos do documento)

Mudança 'material' = diferença de mais de 20% no total de juros pagos, ou a regra sem juros e o leitor com (cobertura indefinida na regra) ou o contrário. EBIT não entra. No TTM, o ITR é acumulado do ano + exercício anterior - acumulado do ano anterior: o erro de um documento chega ao TTM só em parte.

| Classe | documentos | ponderado |
|---|---|---|
| ambos zero | 46/115 = 40.0% [32.8%-47.7%] | 8.0% [3.2%-18.5%] (n efetivo 37.0; população est. 5394) |
| igual (±5%) | 58/115 = 50.4% [42.8%-58.0%] | 87.2% [75.6%-93.7%] (n efetivo 37.0; população est. 5394) |
| moderada (5-20%) | 0/115 = 0.0% [0.0%-2.3%] | 0.0% [0.0%-6.8%] (n efetivo 37.0; população est. 5394) |
| material (>20%) | 1/115 = 0.9% [0.2%-3.8%] | 1.5% [0.2%-9.4%] (n efetivo 37.0; população est. 5394) |
| material: regra sem juros, leitor com | 8/115 = 7.0% [4.0%-11.9%] | 1.9% [0.3%-10.0%] (n efetivo 37.0; população est. 5394) |
| material: regra com juros, leitor sem | 2/115 = 1.7% [0.6%-5.1%] | 1.4% [0.2%-9.3%] (n efetivo 37.0; população est. 5394) |
| **material (soma das três últimas)** | 11/115 = 9.6% [5.9%-15.0%] | 4.8% [1.5%-14.3%] (n efetivo 37.0; população est. 5394) |

Entre os materiais, a regra subestima os juros (cobertura superestimada) em 8 de 11 documentos.

## Divergências linha a linha

Linhas fora das filhas de J. Tipos: **regra usou, leitor não J**; **leitor J, regra não usou**; **leitor P ou A** (listadas à parte).

| ID | Doc | Data | Código | Descrição | Valor | Regra | Leitor | Motivo do leitor |
|---|---|---|---|---|---|---|---|---|
| 0004d | ITR | 2026-06-30 | 6.01.03.02 | Juros pagos s/ empréstimos, debêntures e arrendamentos a pagar | -397627 | nao_candidata | J | juros pagos s/ empréstimos, debêntures e arrendamentos, em caixa |
| 048bb | DFP | 2023-12-31 | 6.01.03.01 | Juros pagos, empréstimos, financiamentos e aquisições | -490627 | usada | A | juros pagos de empréstimos misturados com juros de aquisições (N); proporção desconhecida |
| 09de6 | DFP | 2024-12-31 | 6.03.04 | Amortização de empréstimos - juros | 0 | nao_candidata | J | amortização de empréstimos - juros (valor zero) |
| 1a86b | ITR | 2022-03-31 | 6.01.02.07 | Juros pagos sobre emprés. e financ., arrends., debê. e risco sac. a pagar - montadoras | -742732 | nao_candidata | J | juros pagos sobre empréstimos, arrendamentos, debêntures e risco sacado, em caixa |
| 1f37c | ITR | 2022-03-31 | 6.01.03.02 | Juros Pagos a Parceria Público Privada | -1037 | usada | A | juros pagos a PPP: obrigação de parceria público-privada, não claro se é dívida financeira |
| 30861 | DFP | 2022-12-31 | 6.01.03.02 | Juros Pagos da Parceria Público Privada | -15655 | usada | A | juros pagos a PPP: obrigação de parceria público-privada, não claro se é dívida financeira |
| 43ac7 | ITR | 2024-09-30 | 6.01.02.10 | Pagamento de juros de arrendamentos | 24 | positivo_excluido | J | pagamento de juros de arrendamentos (sinal positivo no arquivo) |
| 764be | DFP | 2017-12-31 | 6.01.03.03 | Juros sobre captação de recursos pagos | 0 | misto_principal | J | juros sobre captação de recursos pagos (valor zero) |
| 764be | DFP | 2017-12-31 | 6.03.04 | Juros sobre captação de recursos pagos | -119932 | misto_principal | J | juros sobre captação de recursos pagos |
| 9be8a | ITR | 2025-03-31 | 6.01.03.04 | Juros pagos/recebidos | -1.05671e+06 | nao_candidata | J | juros pagos/recebidos (líquido, sinal negativo = pagamento) |
| a0982 | ITR | 2021-06-30 | 6.01.03.04 | Pagamentos de juros de instrumento derivativo | -1683 | usada | N |  |
| a0982 | ITR | 2021-06-30 | 6.03.02 | Pagamento de juros de empréstimos (principal) | 0 | misto_principal | J | pagamento de juros de empréstimos (valor zero; rótulo traz '(principal)' mas valor é zero) |
| a0982 | ITR | 2021-06-30 | 6.03.03 | Pagamento de juros de debêntures (principal) | 0 | misto_principal | J | pagamento de juros de debêntures (valor zero; rótulo traz '(principal)' mas valor é zero) |
| b03ba | DFP | 2023-12-31 | 6.01.03.04 | Juros pagos em operações com derivativos | -18814 | usada | N |  |
| b2420 | ITR | 2025-06-30 | 6.01.02.17 | Juros e Multas Pagos | -607 | usada | N |  |
| b6970 | ITR | 2018-06-30 | 6.03.04 | Juros sobre captação de recursos pagos | -53747 | misto_principal | J | juros sobre captação de recursos pagos |
| c2bc2 | DFP | 2025-12-31 | 6.03.08 | Caixa líquido de custos financeiros, exceto juros | -3.10364e+06 | usada | N |  |
| de25e | DFP | 2023-12-31 | 6.01.02.10 | Juros pagos s/ emprést., financ., arrend. a pagar e arrend. dir. de uso | -852370 | nao_candidata | J | juros pagos s/ empréstimos, financiamentos, arrendamentos e direito de uso |
| ea798 | DFP | 2025-12-31 | 6.01.03.04 | Juros Pagos/Recebidos | -5.0524e+06 | nao_candidata | J | juros pagos/recebidos (líquido, sinal negativo = pagamento) |

Total de divergências de linha: 19.

### Linhas P ou A do leitor em que a regra e o leitor concordam em não usar (informativo)

| ID | Código | Descrição | Valor | Regra | Leitor | Motivo |
|---|---|---|---|---|---|---|
| 0004d | 6.01.03.06 | Juros pagos sobre arrendamento por direito de uso e aquisição de empresas | -60611 | nao_candidata | A | juros pagos de arrendamento IFRS16 misturados com juros de aquisição de empresas (N); proporção desconhecida |
| 01eeb | 6.03.07 | Pagamentos de arrendamentos Principal e Juros Pagos | -480722 | misto_principal | P | arrendamentos principal e juros numa linha só |
| 141b6 | 6.03.14 | Arrendamento (Pagamentos de principal e juros) | -41500 | misto_principal | P | arrendamento principal e juros numa linha só |
| 1f37c | 6.03.06 | Pagamento do Principal e Juros Cemig | 0 | misto_principal | P | principal e juros Cemig numa linha (valor zero) |
| 1f37c | 6.03.08 | Pagamento de Principal e Juros Débitos Concessões | 0 | misto_principal | P | principal e juros débitos concessões numa linha (valor zero) |
| 20cfd | 6.01.02.07 | Amortização de Debêntures e Juros pagos | -36423 | misto_principal | P | amortização de debêntures e juros pagos numa linha só |
| 2d44a | 6.03.06 | Juros pagos em empréstimos e contas a pagar por aquisição societária | -13968 | nao_candidata | A | juros pagos de empréstimos misturados com juros de contas a pagar por aquisição societária (N); proporção desconhecida |
| 30861 | 6.03.06 | Pagamento do Principal e Juros Cemig | 0 | misto_principal | P | principal e juros Cemig numa linha (valor zero) |
| 30861 | 6.03.08 | Pagamento de Principal e Juros Débitos Concessões | 0 | misto_principal | P | principal e juros débitos concessões numa linha (valor zero) |
| 30861 | 6.03.14 | Juros Capitalizados | 0 | nao_candidata | A | juros capitalizados (valor zero): não está claro se é pagamento em caixa de juros da dívida |
| 36ea3 | 6.03.04 | Pagamentos de arrendamentos - Principal e juros pagos | -265610 | misto_principal | P | arrendamentos principal e juros numa linha só |
| 3cd32 | 6.03.10 | Pagamento de juros sobre debentures - principal | -60000 | misto_principal | A | descrição diz juros sobre debêntures mas termina em principal; não dá para saber se é juros ou amortização |
| 41749 | 6.03.09 | Pagamento de principal e juros - arrendamentos | -8030 | misto_principal | P | principal e juros de arrendamentos numa linha só |
| 4b79f | 6.03.09 | Pagamento do principal e juros de arrendamentos | -34249 | misto_principal | P | principal e juros de arrendamentos numa linha só |
| 4d1a1 | 6.03.10 | Pagamento de principal e juros - arrendamentos | -10785 | misto_principal | P | principal e juros de arrendamentos numa linha só |
| 5be23 | 6.03.07 | Pagamento do principal e juros de arrendamentos | -387167 | misto_principal | P | principal e juros de arrendamentos numa linha só |
| 74fee | 6.03.04 | Pagamentos de Principal e Encargos Sobre Financiamentos | -165369 | misto_principal | P | pagamentos de principal e encargos numa linha só |
| 7b62b | 6.03.07 | Pagamentos Arrendamentos (Principal e Juros) | -3614 | misto_principal | P | arrendamentos principal e juros numa linha só |
| 7dbe1 | 6.03.14 | Arrendamento (pagamentos principal e juros) | -12653 | misto_principal | P | arrendamento principal e juros numa linha só |
| 886a8 | 6.03.03 | Pagamentos de empréstimos e financiamentos e juros | -766025 | misto_principal | P | pagamentos de empréstimos e financiamentos e juros numa linha só |
| 99d4f | 6.03.04 | Pagamento de principal e juros sobre arrendamentos | -53155 | misto_principal | P | pagamento de principal e juros sobre arrendamentos numa linha só |
| cacf7 | 6.03.07 | Amortização de Principal e Juros de Financiamentos | -59126 | misto_principal | P | amortização de principal e juros de financiamentos numa linha só |
| d279b | 6.03.06 | Juros pagos em amortização de empréstimos, debêntures e contas a pagar por aquisição societária | -6898 | nao_candidata | A | juros pagos de empréstimos/debêntures misturados com juros de contas a pagar por aquisição societária (N); proporção desconhecida |

## Divergências por documento (mais de 5% de diferença entre jp da regra e total do leitor)

| ID | Doc | Data | Estrato | jp regra | n linhas regra | total leitor | classe J5 | notas do leitor |
|---|---|---|---|---|---|---|---|---|
| 0004d | ITR | 2026-06-30 | S2 | 0 | 0 | 397627 | aparece | 6.01.03.06 (60611) excluída do total: mistura juros de arrendamento com juros de aquisição de empresas |
| 048bb | DFP | 2023-12-31 | S1 | 490627 | 1 | 0 | some | 6.01.03.01 (490627) excluída do total por misturar juros de aquisições |
| 1a86b | ITR | 2022-03-31 | S2 | 0 | 0 | 742732 | aparece |  |
| 43ac7 | ITR | 2024-09-30 | S2 | 0 | 0 | 24 | aparece | valor positivo em linha de juros (24), total em valor absoluto |
| 764be | DFP | 2017-12-31 | S3 | 0 | 0 | 119932 | aparece | instituição financeira/seguradora; 'captação de recursos' tratada como dívida |
| 9be8a | ITR | 2025-03-31 | S2 | 0 | 0 | 1056709 | aparece | valor líquido de juros pagos/recebidos |
| b2420 | ITR | 2025-06-30 | S1 | 607 | 1 | 0 | some | 6.01.02.17 juros e multas pagos (-607) tratado como N (provavelmente tributário); sem dívida |
| b6970 | ITR | 2018-06-30 | S3 | 0 | 0 | 53747 | aparece | instituição financeira/seguradora; 'captação de recursos' tratada como dívida |
| c2bc2 | DFP | 2025-12-31 | S1 | 3990518 | 2 | 886883 | material_20 | 6.03.08 caixa líquido de custos financeiros exceto juros tratado como N |
| de25e | DFP | 2023-12-31 | S2 | 0 | 0 | 852370 | aparece | juros de arrendamento incluídos na mesma linha; 6.03.03 tratado como principal |
| ea798 | DFP | 2025-12-31 | S2 | 0 | 0 | 5052396 | aparece | valor líquido de juros pagos/recebidos |

## Notas do leitor sobre juros capitalizados ou de arrendamento

- 0004d (ITR 2026-06-30): 6.01.03.06 (60611) excluída do total: mistura juros de arrendamento com juros de aquisição de empresas
- 09de6 (DFP 2024-12-31): 6.03.05 arrendamentos pago -27537 tratado como principal; operação tem juros de arrendamento 12257 nos ajustes sem pagamento de juros separado
- 1635a (DFP 2025-12-31): pagamentos de arrendamentos 6.03.04 (-57447) tratado como principal; encargos de arrendamento só nos ajustes
- 1acf9 (DFP 2022-12-31): parcela capitalizada dos encargos 6.01.01.10 = 0
- 206df (DFP 2025-12-31): juros de arrendamento (5177) incluídos no total
- 2d207 (DFP 2024-12-31): juros de arrendamento incluídos na mesma linha
- 3b568 (ITR 2023-09-30): juros de arrendamento (23676) incluídos no total
- 3dd20 (ITR 2024-03-31): juros de arrendamento (87946) incluídos; derivativos e custos bancários de derivativos tratados como N
- 4c538 (DFP 2019-12-31): juros de arrendamento (38622) incluídos
- 4e278 (ITR 2018-03-31): dívida relevante sem juros pagos no DFC; juros de arrendamento só nos ajustes
- 601ea (DFP 2025-12-31): juros de arrendamento (34000) incluídos; derivativos pagos tratados como N
- 74712 (DFP 2023-12-31): juros de arrendamento (184) incluídos
- 8450d (ITR 2023-03-31): juros de arrendamento (34674) incluídos; linhas de juros duplicadas em 6.01.02 e 6.01.03, as de 6.01.03 com valor zero
- 8e8c3 (ITR 2022-03-31): juros de arrendamento (7136) incluídos
- 9cdeb (ITR 2023-06-30): juros de arrendamento (160440) incluídos
- a0982 (ITR 2021-06-30): juros de arrendamento (100) incluídos; 6.01.03.04 juros de derivativo (-1683) tratado como N (liquidação de derivativo, não juros da dívida)
- b03ba (DFP 2023-12-31): juros de arrendamento (293585) incluídos; 6.01.03.04 juros pagos em derivativos (-18814) tratado como N; 6.03.11 custos de repactuação (-25404) N
- de25e (DFP 2023-12-31): juros de arrendamento incluídos na mesma linha; 6.03.03 tratado como principal
- e5f96 (DFP 2024-12-31): juros de arrendamento (80) incluídos
- f5ea9 (DFP 2018-12-31): dívida relevante sem juros pagos no DFC; 6.03.10 leasing financeiro tratado como principal; juros de arrendamento só nos ajustes
- f69d1 (ITR 2021-06-30): juros de arrendamento (6000) incluídos; derivativos líquidos tratados como N
- f98c2 (ITR 2026-03-31): juros de arrendamento (16903) incluídos

## Consistência interna do leitor

Documentos em que o `total` do leitor difere da soma das linhas J (sem filhas de J): 0 de 115.

