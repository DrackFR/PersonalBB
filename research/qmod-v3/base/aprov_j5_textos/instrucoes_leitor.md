# Instruções ao leitor -- rotulagem às cegas de linhas do DFC

Você vai ler textos curtos de demonstrações de fluxo de caixa (DFC) de companhias abertas brasileiras e **rotular
cada linha** dos grupos 6.01 (atividades operacionais) e 6.03 (atividades de financiamento). O objetivo é saber, para
cada documento, **quanto a companhia pagou em caixa de juros da dívida financeira** (juros pagos).

## O que você tem e o que não deve fazer
- Leia só os arquivos desta pasta: `visor.txt` (todos os documentos, em ordem de ID) ou os `<ID>.txt` (um por documento).
- Não abra outros arquivos do projeto, não consulte a internet, não tente descobrir qual é a companhia, não leia código
  nem relatórios do pipeline e **nunca** abra a pasta `aprov_j5_chave/`. Rotule só pelo que está no texto.
- Não edite os textos. Grave apenas `rotulos.json` nesta pasta (formato abaixo). Rotule cada documento por si; não tente
  adivinhar o desenho da amostra nem o que alguma regra automática faria.

## Cada texto traz
1. Tipo do documento (DFP = anual, ITR = trimestral) e data de referência. No ITR o DFC é o acumulado do ano até a data.
2. `[CONTEXTO]` resultado financeiro (3.06 e 3.06.02 da DRE) e empréstimos/financiamentos do balanço (2.01.04, 2.02.01 e
   filhas): **só para você entender a empresa; não são para rotular.**
3. `[DFC: LINHAS 6.01 E 6.03 -- ROTULAR TODAS]`: uma linha por conta, na ordem original, no formato
   `código | descrição | valor`. Valores em R$ mil, com o sinal do arquivo (pagamento = negativo).

## Rótulos (todas as linhas do DFC, sem exceção)
- **J** -- pagamento **em caixa** de **juros** de empréstimos, financiamentos, debêntures, notas promissórias/CCB e
  similares, ou de arrendamento financeiro/leasing (juros do arrendamento, quando a linha for só de juros). Vale em 6.01
  ou em 6.03. Inclui juros de empréstimos com partes relacionadas, se a linha for de juros de empréstimo.
- **M** -- a linha **mistura** juros com principal (ex.: "pagamento de empréstimos, juros e encargos") ou juros com outra
  coisa sem separar (ex.: "juros e variação cambial pagos", "juros e comissões", "encargos e tributos"). Também vale M
  para uma linha-soma que reúne principal e juros e é detalhada em filhas.
- **N** -- **não** é pagamento de juros da dívida: totais e subtotais, lucro e ajustes, variações de ativos e passivos,
  principal/amortização/captação, dividendos e juros sobre capital próprio, juros **recebidos**, juros e encargos
  **apropriados/provisionados** ou "a pagar" (despesa sem caixa, normalmente nos ajustes ao lucro), imposto pago etc.
- **A** -- **ambíguo**: o texto não permite decidir (ex.: "juros pagos" sem dizer de quê; juros de parcelamento de
  tributos ou de fornecedores; liquidação de swap/derivativo com juros). Na dúvida entre J e outra coisa, use A e explique.

Regras de bom senso:
- Rotule cada linha pelo que ela diz, olhando também o código (uma filha lê-se à luz da mãe).
- Se uma linha J tem filhas que apenas a detalham, rotule a mãe e as filhas conforme o que cada uma é (as filhas de juros
  também J). **Não some duas vezes** no total (item abaixo).
- Use o contexto (dívida no balanço, 3.06.02) só para calibrar: uma empresa com dívida e sem nenhuma linha J pode ter os
  juros dentro de uma linha M ou em outro grupo do DFC que não aparece aqui (6.02); descreva isso em `notes`.
- **Todo J, M ou A precisa de um motivo de uma linha** (em `motivos`).

## Total do documento
`total` = soma dos valores das linhas **J**, em R$ mil, **como número positivo** (soma dos valores absolutos), contando
cada pagamento uma vez (se mãe e filhas são J, conte só a mãe). Se não houver linha J, `total` = 0.

## Anotações (`notes`, texto livre; "" se nada)
Registre quando visível: juros **capitalizados** (ex.: linhas de juros pagos capitalizados, ou que o texto indique estarem
em investimento), juros de **arrendamento** (IFRS 16) incluídos ou separados, valor positivo em linha de juros, dívida
no balanço sem juros no DFC, qualquer dúvida relevante sobre o total.

## Formato de `rotulos.json`
Um objeto JSON com uma chave por ID (todos os IDs de `amostra_ids.txt`):

```json
{
  "a1b2c": {
    "lines":   {"6.01": "N", "6.01.01": "N", "6.01.02.05": "J", "6.03.02": "M"},
    "motivos": {"6.01.02.05": "juros pagos de empréstimos e debêntures, em caixa",
                "6.03.02": "pagamento de principal e juros numa linha só"},
    "total": 1234,
    "notes": ""
  }
}
```
- `lines` tem **todas** as contas do bloco DFC do documento (cada código uma vez) com um de `J`, `M`, `N`, `A`.
- `motivos` tem uma entrada para cada código rotulado J, M ou A.
- `total` é número (R$ mil, >= 0). `notes` é texto.
Quando terminar, avise que o arquivo está pronto; **não** rode nenhum programa.
