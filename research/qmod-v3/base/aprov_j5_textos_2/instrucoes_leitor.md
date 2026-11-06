# Instruções ao leitor (v2) -- rotulagem às cegas de linhas do DFC

Você vai ler textos curtos de demonstrações de fluxo de caixa (DFC) de companhias abertas brasileiras e **rotular
cada linha** dos grupos 6.01 (atividades operacionais) e 6.03 (atividades de financiamento). O objetivo é saber, para
cada documento, **quanto a companhia pagou em caixa de juros da dívida**, segundo a definição abaixo. Rotule contra a
**definição**, não contra o que você imagina que algum programa faria.

## Definição: "juros pagos do J5"
**Juros pagos do J5** = juros pagos **em caixa** sobre empréstimos, financiamentos, debêntures, bonds, CRI/CCB/notas
(promissórias, comerciais etc.) e passivos de arrendamento (IFRS 16), **incluindo as linhas que reúnem esses juros com
variação monetária ou cambial, comissões, taxas ou encargos da mesma dívida**. Vale em 6.01 ou em 6.03, em qualquer
nível de detalhe.

## O que você tem e o que não deve fazer
- Leia só os arquivos desta pasta: `visor.txt` (todos os documentos, em ordem de ID) ou os `<ID>.txt` (um por documento).
- Não abra outros arquivos do projeto, não consulte a internet, não tente descobrir qual é a companhia, não leia código
  nem relatórios do pipeline e **nunca** abra a pasta `aprov_j5_chave_2/` nem a `aprov_j5_chave/`. Rotule só pelo texto.
- Não edite os textos. Grave apenas `rotulos.json` nesta pasta (formato abaixo). Rotule cada documento por si; não tente
  adivinhar o desenho da amostra.

## Cada texto traz
1. Tipo do documento (DFP = anual, ITR = trimestral) e data de referência. No ITR o DFC é o acumulado do ano até a data.
2. `[CONTEXTO]` resultado financeiro (3.06 e 3.06.02 da DRE) e empréstimos/financiamentos do balanço (2.01.04, 2.02.01 e
   filhas): **só para você entender a empresa; não são para rotular.**
3. `[DFC: LINHAS 6.01 E 6.03 -- ROTULAR TODAS]`: uma linha por conta, na ordem original, no formato
   `código | descrição | valor`. Valores em R$ mil, com o sinal do arquivo (pagamento = negativo).

## Rótulos (todas as linhas do DFC, sem exceção)
- **J** -- está na definição acima: pagamento em caixa de juros da dívida (inclusive de arrendamento), ainda que a linha
  traga junto variação monetária/cambial, comissões, taxas ou encargos **da mesma dívida**. Uma linha chamada só
  "Juros pagos" ou "Juros líquidos pagos" (e variantes simples) **conta como J**, a menos que o texto mostre que é outra coisa.
- **P** -- a linha **reúne juros com principal** (ex.: "pagamento de empréstimos, principal e juros", "amortização e
  juros"). Por definição fica **fora** do J5: não é J.
- **N** -- **não** é pagamento de juros da dívida: totais e subtotais, lucro e ajustes, variações de ativos e passivos,
  principal/amortização/captação isolados, dividendos e **juros sobre capital próprio (JCP)**, juros **recebidos**,
  juros e encargos **apropriados/provisionados** ou "a pagar" (despesa sem caixa, normalmente nos ajustes ao lucro),
  juros de **parcelamento de tributos**, juros a **fornecedores**, juros ou atualização de **aquisições** de empresas/
  ativos, imposto pago etc.
- **A** -- **realmente indecidível** com o texto que há. Use com parcimônia: se a definição resolve (por exemplo,
  "Juros pagos" simples), não use A. Explique no motivo o que faltou saber.

Regras de bom senso:
- Rotule cada linha pelo que ela diz, olhando também o código (uma filha lê-se à luz da mãe).
- Se uma linha J tem filhas que apenas a detalham, rotule a mãe e as filhas conforme o que cada uma é (as filhas de juros
  também J). **Não some duas vezes** no total (item abaixo).
- O contexto (dívida no balanço, 3.06.02) serve só para calibrar; um documento com dívida e sem nenhuma linha J pode ter
  juros dentro de uma linha P ou em outro grupo do DFC que não aparece aqui; descreva isso em `notes`.
- **Todo J, P ou A precisa de um motivo de uma linha** (em `motivos`).

## Total do documento
`total` = soma dos valores das linhas **J**, em R$ mil, **como número positivo** (soma dos valores absolutos), contando
cada pagamento uma vez (se mãe e filhas são J, conte só a mãe). Se não houver linha J, `total` = 0.

## Anotações (`notes`, texto livre; "" se nada)
Registre quando visível: juros **capitalizados**, juros de **arrendamento** (IFRS 16) incluídos ou separados, valor
positivo em linha de juros, dívida no balanço sem juros no DFC, qualquer dúvida relevante sobre o total.

## Formato de `rotulos.json`
Um objeto JSON com uma chave por ID (todos os IDs de `amostra_ids.txt`):

```json
{
  "a1b2c": {
    "lines":   {"6.01": "N", "6.01.01": "N", "6.01.02.05": "J", "6.03.02": "P"},
    "motivos": {"6.01.02.05": "juros pagos de empréstimos e debêntures, em caixa",
                "6.03.02": "pagamento de principal e juros numa linha só"},
    "total": 1234,
    "notes": ""
  }
}
```
- `lines` tem **todas** as contas do bloco DFC do documento (cada código uma vez) com um de `J`, `P`, `N`, `A`.
- `motivos` tem uma entrada para cada código rotulado J, P ou A.
- `total` é número (R$ mil, >= 0). `notes` é texto.
Quando terminar, avise que o arquivo está pronto; **não** rode nenhum programa.
