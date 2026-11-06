# Aprovação do J5: juros pagos (rc6)

O J5 passou a usar os juros pagos do DFC na rc6, por decisão do autor (seção 1.11 da especificação). A busca das linhas de juros foi medida em duas leituras cegas. Contagem em linhas e documentos (empresas entre parênteses, quando relevante). Intervalos de Wilson, com 90%. Os ponderados usam o tamanho de cada estrato, com o n efetivo de Kish.

## Rodadas

| Rodada | Arquivo | Amostra | Regra lida | Uso |
|---|---|---|---|---|
| 1 | `aprovacao_j5.md` | 120 documentos (99 empresas), semente 20261103 | `cvm_financeiro.py` `f0552ccd…c797`, `regra_juros` `33759248…c666` | **Desenvolvimento.** Achou problemas de definição e de busca; a regra foi revista depois |
| 2 | `aprovacao_j5_2.md` | 115 documentos novos (89 empresas), semente 20261104, nenhum documento da rodada 1 | `cvm_financeiro.py` `d0a34740…2c96c2cff`, `regra_juros` `4ecb5f90…17ca` | **Medida da regra registrada** |

**Desenho.** A amostra é estratificada pelo resultado da regra, separadamente em DFP e ITR:

- S1: a regra achou juros pagos;
- S2: a regra não achou, e a empresa tem dívida;
- S3: a regra marcou uma linha que mistura principal.

Os textos traziam todas as linhas de 6.01 e 6.03, sem o nome da empresa nem as marcas da regra. A chave ficou selada à parte. Os rótulos foram selados com SHA-256 antes da pontuação. Cada rodada teve um leitor diferente, que não viu o código da regra.

## Rodada 1 (desenvolvimento)

- **Documentos com mudança material no insumo do J5:** cerca de 30% ponderado (DFP 29,5%; ITR 33,0%). Material quer dizer diferença acima de 20%, ou juros que aparecem ou somem.
- **Causas:**
  - **Definição.** Juros de arrendamento (IFRS 16) estavam fora da regra. Desde o IFRS 16 eles também ficam fora do EBIT, então pertencem ao denominador.
  - **Instrução do leitor.** Pedia "ambíguo" para "juros pagos" sem objeto, que pela IAS 7 se refere normalmente a empréstimos.
  - **Formas não previstas:** "liquidação de juros", "amortização de encargos", "juros liquidados debêntures/bonds", "encargos de dívidas pagos" e juros em 6.03 sem a palavra "pago".
- **Correções:**
  - a definição passou a incluir os arrendamentos e os juros junto com variação monetária, cambial ou encargos da mesma dívida;
  - linhas que juntam principal continuam fora;
  - a busca passou a aceitar essas formas.

  Depois disso, a rodada 1 é desenvolvimento.

## Rodada 2 (regra registrada)

**Linhas** (regra "usada" contra J do leitor; P = juros com principal, fora por definição):

| | DFP | ITR | DFP + ITR |
|---|---|---|---|
| Linhas usadas pela regra que o leitor rotulou J | 42/46 = 91,3% [82,0; 96,0] | 51/54 = 94,4% [86,9; 97,8] | **93/100 = 93,0% [87,6; 96,2]** |
| Linhas J do leitor que a regra usou | 42/47 = 89,4% [79,7; 94,7] | 51/58 = 87,9% [79,2; 93,3] | **93/105 = 88,6% [82,5; 92,7]** |
| Linhas usadas pela regra que o leitor rotulou P | — | — | 0/100 |
| Linhas "mistura principal" da regra que o leitor rotulou P | — | — | 18/24 = 75,0% (5 eram J) |

**Documentos** (juros pagos da regra contra o total do leitor):

| | DFP | ITR | DFP + ITR |
|---|---|---|---|
| Dentro de ±5%, ponderado | 90,0% [75,7; 96,3] | 97,0% [84,5; 99,5] | **95,2% [85,7; 98,5]** |
| Mudança material no insumo do J5, na amostra | 5/55 = 9,1% | 6/60 = 10,0% | 11/115 = 9,6% [5,9; 15,0] |
| Mudança material no insumo do J5, ponderada | 10,0% [3,7; 24,3] | 3,0% [0,5; 15,5] | **4,8% [1,5; 14,3]** |

**Os 11 documentos materiais:**

- **8 em que a regra não acha juros e o leitor acha.** Neles, o J5 cai na regra de dado ausente da seção 4: o limite pela despesa bruta ou o inconclusivo com trava de compras. Não há aprovação automática. As descrições:
  - trazem "a pagar" no nome do passivo ("juros pagos s/ empréstimos… a pagar"), excluídas pela proteção contra provisões;
  - são "juros pagos/recebidos" líquidos;
  - são juros de "captação de recursos" de duas empresas do plano financeiro, em que o J5 não se aplica.
- **2 em que a regra acha e o leitor não:**
  - juros de empréstimos misturados com juros de aquisições;
  - juros e multas, provavelmente tributários.
- **1 com diferença acima de 20%:** "caixa líquido de custos financeiros, exceto juros", somado indevidamente.
- **Em 8 dos 11, a regra subestima os juros**, o que superestima a cobertura.

## O que se sabe da regra registrada

- **As taxas da rodada 2 medem a regra registrada.** Ela não mudou depois da leitura. Os erros acima ficam como estão e são relatados com o resultado.
- **Juros pagos não são a despesa de juros por competência.**
  - Seguem o desembolso: carência, postergação e o calendário de pagamentos deslocam o valor.
  - Podem incluir juros capitalizados (IAS 7).
  - Por isso, pagamento zero com dívida não aprova (seção 4).
- **Um leitor por rodada.** O leitor não via o nome da empresa.
- **Análise complementar:** o resultado financeiro líquido (3.06) é calculado e mostrado na ficha, sem entrar na decisão.
