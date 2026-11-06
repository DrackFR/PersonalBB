# Aprovação de dados J2: erro do classificador de parecer (leitura cega)

Parte J2 da aprovação de dados (seção 14.10). Regra avaliada: `classe_ampliada`/`classes_ampliada` de `parecer` (base reconstruída em 2026-11-02, com `classes_ampliada`). Script: `pipeline/aprov_j2.py` (stdlib, semente 20261102). Por relatório: `base/aprovacao_j2.csv`. Tabelas completas: `base/aprov_j2_textos/tabelas.md`. Nenhum retorno ou desempenho foi calculado.

## Protocolo

1. **Amostra** (`aprov_j2.py amostra`, gravada antes de qualquer leitura): 55 relatórios. Sinalizados (40): adversa 5, abstenção 9, continuidade 16, ressalva 10 (classe efetiva), dos quais 12 com dt_refer ≤ 2015; 29 DFP e 26 ITR no total. Limpos: 15 (4 até 2015). No máximo um relatório por empresa, exceto quando faltaram candidatos.
   - Relevância: ação (ISIN `ACN`/`CDA`) com `sessoes_neg_252 ≥ 200` e `vol_medio_63 ≥ 2e6` em até 12 meses após `dt_receb`. ISIN→cd_cvm via `ticker_intervalo` de 2018 em diante; antes, raiz do ticker igual aos caracteres 3–6 do ISIN.
   - 53 de 55 são relevantes. **Exceção:** adversa/até 2015 não tinha nenhum candidato relevante (0 de 12), e os 2 sorteados vêm de todas as empresas.
   - **Adversa/pós-2015:** só 7 candidatos relevantes, de poucas empresas. Indústrias J. B. Duarte aparece 3 vezes (R25637, R39727, R91499), então o estrato adversa cobre só 3 empresas.
   - A reclassificação dos textos extraídos dos zips coincidiu 55/55 com a base.
2. **Cegamento.** Cada texto foi gravado em `aprov_j2_textos/<ID>.txt`, com ID aleatório e sem a classe; a chave fica em `chave.json`. A chave e as classes só foram abertas depois de gravar os 55 rótulos (`rotulos.json`, sha256 `69b4a247…255ca6`, 2026-11-03T02:10Z). O leitor via o nome da empresa (inevitável).
3. **Leitura** (`aprov_j2.py ver`): leitura integral, com duas exceções:
   - frases-padrão de responsabilidade (lista do leitor, independente do classificador) foram omitidas; nunca se omite uma frase com termo de modificação (ressalv, advers, absten, incerteza, continuidade, ênfase, "não expressamos"…);
   - frases longas sem esses termos e sem opinião/conclusão/base/distorção (procedimentos de PAA) foram truncadas a 90 caracteres.

   **Rótulo (d):** seção MURGC ou ênfase que afirma incerteza relevante/significativa sobre a continuidade **da entidade**. Uma incerteza que só aparece como base de abstenção ou adversa entra no efeito J2a por (a)/(b).

## Resultados (Wilson 90%)

**Por tipo, amostra sinalizada (n=40)**

| tipo | FP: regra acha, leitura não | FN: leitura acha, regra não |
|---|---|---|
| adversa | 0/5 = 0% [0; 35] | 0/5 = 0% [0; 35] |
| abstenção | **7/10 = 70% [44; 87]** | 0/3 = 0% [0; 47] |
| continuidade | **6/19 = 32% [17; 50]** | 0/13 = 0% [0; 17] |
| ressalva | 0/13 = 0% [0; 17] | 0/13 = 0% [0; 17] |

**Amostra limpa (n=15):** a leitura não achou nenhuma modificação, 0/15 = 0% [0; 15] para cada tipo e para o efeito J2.

**Efeito J2 (linhas: regra `classe_ampliada`; colunas: leitura)**

| regra \ leitura | J2a | J2b | limpo |
|---|---|---|---|
| J2a | 18 | 1 | 11 |
| J2b | 0 | 10 | 0 |
| limpo | 0 | 0 | 15 |

- Eliminações falsas: **12/30 = 40% [27; 55]** (11 com leitura limpa, 1 troca J2b→J2a). Ponderado pelos candidatos relevantes de cada estrato: cerca de 41%.
- Eliminações perdidas: 0/18 = 0% [0; 13].
- Troca J2a→J2b: 0/10 = 0% [0; 21].
- Concordância de efeito: 43/55 = 78% [68; 86].
- Sensibilidade: se a continuidade de controlada/investida contar como J2a (R37905, R99721), as eliminações falsas caem para 10/30 = 33% [21; 48].

**Comparação na mesma amostra**

| leitura da regra | eliminações falsas | eliminações perdidas | concordância |
|---|---|---|---|
| `classe_ampliada` | 12/30 = 40% | 0/18 = 0% | 43/55 |
| `classe` | 6/18 = 33% [18; 53] | 6/18 = 33% [18; 53] | 43/55 |
| `classe_literal` | 18/30 = 60% [45; 73] | 6/18 = 33% [18; 53] | 30/55 |

- `classe` perde as variantes de ITR ("conclusão adversa"/"abstenção de conclusão") e o termo pré-2016 "incerteza significativa". A ampliação está certa e não errou nenhum J2a verdadeiro; o erro dela é só de excesso.
- `classe_literal` é inutilizável.

## Padrões de erro (todos falsos positivos)

1. **"não expressamos opinião" fora de abstenção** (5 eliminações falsas):
   - frase de PAA sem "uma": "portanto, não expressamos opinião separada sobre esses assuntos" (R13193 Tecnisa 2017, R99235 Focus 2019);
   - saldos de abertura/comparativos não auditados: "Não fomos contratados para auditar … e, portanto, não expressamos opinião nem nenhuma forma de asseguração sobre as referidas demonstrações" (R07158 Gafisa 2018; também R05693 CESP 2013 e R30563 Cosan 2013, este com "assegur ação" partido).
2. **Referência a relatório anterior com "emitido/emitida"** (escapa de `emitiram|emitimos`): "Este relatório de revisão substitui o anteriormente emitido em 22 de dezembro de 2017, com abstenção de conclusão" (R63693 JBS ITR 2T17: J2b virou J2a; o mesmo em R68240 Cagece, sem mudar o efeito).
3. **Frase-padrão NBC TA 570 não removida** (4 eliminações falsas):
   - variante com "incerteza significativa": "concluímos sobre a adequação do uso … se existe uma incerteza significativa em relação a eventos ou condições" (R63535 Bradespar 2017, R80635 Bradesco 2019, R97608 Mills 2016);
   - palavra partida: "se ex iste incerteza relevante" (R99131 Tupy 2016).
4. **Continuidade de controlada/investida** (2, ambíguo): "incerteza significativa que pode levantar dúvida significativa quanto à capacidade de continuidade operacional da controlada" (R37905 Equatorial ITR 1T14, CELPA; R99721 Cemig 2015, Renova).

## Correção proposta (não pontuada nesta amostra)

Em `B_FRASE` (frase removida antes da busca), acrescentar:
- `opiniao separada|conclusao separada`
- `nao fomos contratados|fomos contratados somente`
- `(anteriormente|originalmente) emitid|emitid[oa]s? anteriormente|substitui o`
- `concluimos sobre a adequacao do uso` (remove a frase NBC TA 570 inteira, qualquer que seja a redação)
- trocar `se (existe|…) (uma )?incerteza relevante` por `se (ex ?iste|existir|ha|houver) (uma )?incerteza (relevante|significativa)`

Continuidade: depois de decidir a política (sugestão: continuidade de controlada/coligada/investida não é J2a, mas vai para a ficha), ignorar a ocorrência quando a mesma frase tiver `continuidade operacional d[ao]s? (controlad|investid|coligad)`, ou quando nomear outra entidade sem "companhia/entidade/grupo".

Com essas mudanças, 10 (ou 12, conforme a política) das 12 eliminações falsas desapareceriam, sem afetar nenhum dos 18 J2a verdadeiros, por inspeção. Isso **não** é uma medida: a regra nova precisa de uma amostra nova, com:
- **≥ 50 relatórios J2a pela regra nova** (0 erros dão limite superior de 90% de 5,1%; 3 erros, 6% [2; 14]);
- ≥ 15 J2b;
- ≥ 30 limpos (0/30 dá limite de 8,3% para modificações perdidas).

Ao todo, cerca de 95 relatórios, sorteados sem reaproveitar estes 55.

## Limites

- A amostra é pequena por estrato. Adversa tem 3 empresas, e o estrato até 2015 não tem empresas relevantes.
- A leitura truncou texto de PAA. Nenhum PAA lido tratava de continuidade, mas um PAA sobre continuidade poderia ter passado despercebido.
- Leitor único, sem segunda leitura independente.
