# Aprovação de dados J2, 2ª rodada: erro do classificador revisado (leitura cega)

Parte J2 da aprovação de dados (seção 14.10). Regra avaliada: `classe_ampliada`/`classes_ampliada` da tabela `parecer`, já com a revisão de `classifica_parecer` (mais frases-padrão removidas, continuidade de terceiro ignorada, incerteza negada ignorada). A revisão foi ajustada nos 55 relatórios da 1ª rodada, então esta medida usa 95 relatórios novos.

- Script: `pipeline/aprov_j2_2.py` (stdlib, semente 20261103; ferramental copiado de `aprov_j2.py`, sem alterá-lo).
- Por relatório: `base/aprovacao_j2_2.csv`.
- Tabelas completas: `base/aprov_j2_textos_2/tabelas.md`.
- Nenhum retorno ou desempenho foi calculado.

## Protocolo

1. **Amostra.** Sorteada e gravada (`chave.json`) antes de qualquer leitura. Os 55 relatórios de `aprovacao_j2.csv` foram excluídos. Estratos pela classe efetiva atual:

   | estrato | n | até 2015 | DFP/ITR | empresas |
   |---|---|---|---|---|
   | adversa | 4 | 0 | 1/3 | 1 |
   | abstenção | 10 | 4 | 1/9 | 10 |
   | continuidade | 36 | 13 | 16/20 | 29 |
   | ressalva | 15 | 5 | 6/9 | 15 |
   | limpo | 30 | 10 | 15/15 | 30 |

   - **J2a = 50**, dos quais 17 (34%) com dt_refer ≤ 2015.
   - Relevância igual à da 1ª rodada: ação ACN/CDA com `sessoes_neg_252 ≥ 200` e `vol_medio_63 ≥ 2e6` em até 12 meses após `dt_receb`. Os 95 são relevantes; nenhum estrato precisou do recurso a todas as empresas.
   - **Adversa:** só 4 relevantes novos, todos da Indústrias J. B. Duarte (DFP 2019 e ITRs 2020–21), e nenhum até 2015. Entraram todos, como manda o protocolo.
   - **Continuidade:** há 36 vagas e só 29 empresas distintas foram sorteadas, então algumas se repetem (no máximo uma por empresa só quando foi possível).
   - Reclassificar os textos extraídos dos zips dá o mesmo resultado da base em 95 de 95.
2. **Cegamento.** Os textos ficaram em `aprov_j2_textos_2/<ID>.txt`, com ID aleatório, lidos em ordem de ID. A chave e as classes só foram abertas depois de selar os rótulos: `rotulos.json`, sha256 `ae9951e872c78889656e343e865bec20638957f2f8cfe4313699fd57e2eaa93e`, 2026-11-03T02:24:06Z (`selo.txt`). O leitor via o nome da empresa e conhecia o código da regra.
3. **Leitura.** Feita com o visor da 1ª rodada (`ver`), que encurtou o texto de três formas:
   - **Omissão de frases-padrão:** 839 frases, 29,1% dos caracteres.
   - **Truncamento de frases longas:** frases sem termo de modificação nem opinião/conclusão/base (procedimentos de PAA) foram cortadas em 90 caracteres, o que somou 29,0% dos caracteres.
   - **Desvio da regra "nunca omitir":** o visor omite três frases-padrão da NBC TA 570/700 mesmo quando contêm "incerteza" ou "continuidade" ("na elaboração das demonstrações… continuidade operacional", "concluímos sobre a adequação do uso…", "eventos ou condições futuras podem levar…"). Isso aconteceu 73 vezes. Uma conferência posterior mostrou que as 73 eram só esse texto-padrão. Também foi omitida uma frase de PAA sem nenhum termo de modificação (S58342).

   **Política de rótulo (d):** seção MURGC ou ênfase com incerteza relevante/significativa sobre a continuidade **da própria entidade** (ou do grupo). Continuidade só de controlada, investida ou coligada fica fora de (d) e é anotada como `terceiro`. Pela convenção da 1ª rodada, incerteza que aparece só como base de abstenção não é (d); o efeito J2a vem de (b).

## Resultados (Wilson 90%)

**Efeito J2 (linhas: regra; colunas: leitura)**

| regra \ leitura | J2a | J2b | limpo |
|---|---|---|---|
| J2a | 45 | 0 | 5 |
| J2b | 0 | 15 | 0 |
| limpo | 0 | 0 | 30 |

- **Eliminações falsas** (regra J2a, leitura não J2a): **5/50 = 10,0% [5,0; 19,2]**, todas com leitura limpa e nenhuma troca J2b→J2a.
- **Eliminações perdidas** entre as J2a da leitura: **0/45 = 0% [0; 5,7]**.
- **Amostra limpa:** leitura J2a em 0/30 = 0% [0; 8,3]; leitura J2a ou J2b também em 0/30 = 0% [0; 8,3].
- **Regra J2b:** leitura J2a (troca J2a→J2b) em 0/15 = 0% [0; 15,3]; falsa trava em 0/15.
- **Concordância de efeito:** 90/95 = 94,7% [89,6; 97,4].
- **Ponderado** pelos estratos da população relevante (adversa 7, abstenção 16, continuidade 157, ressalva 90, limpo 9.759; IC 90% por Beta-Jeffreys simulada):
  - eliminações falsas: **11,6% [6,4; 23,9]**;
  - limpo com leitura J2a: 0% [0; 8,7];
  - eliminações perdidas estimadas na população: 0.

**Por tipo**

| tipo | FP: regra acha, leitura não | FN: leitura acha, regra não |
|---|---|---|
| adversa | 0/4 = 0% [0; 40] | 0/4 = 0% [0; 40] |
| abstenção | 1/10 = 10% [2; 35] | 0/9 = 0% [0; 23] |
| continuidade | 5/41 = 12% [6; 23] | 0/36 = 0% [0; 7] |
| ressalva | 0/17 = 0% [0; 14] | 0/17 = 0% [0; 14] |

Um dos 5 falsos positivos de continuidade é S19479 (Casas Bahia ITR 2T26). Lá, o subtítulo MURGC está dentro da base da abstenção, e o efeito está certo. Se esse caso contar como (d), o FP de continuidade cai para 4/41.

## Erros (todos eliminações falsas)

| ID | relatório | regra | trecho |
|---|---|---|---|
| S79976 | Light ITR 1T16 | continuidade | "Incerteza significativa que pode levar dúvida à capacidade de continuidade operacional da controlada em conjunto indireta Renova… indicam… dúvida quanto à capacidade de continuidade operacional da Renova e de suas controladas." |
| S89909 | Light DFP 2015 (reemitida) | continuidade | mesmo texto sobre a Renova (controlada em conjunto indireta) |
| S84947 | Cemig DFP 2019 | continuidade | "Risco de continuidade operacional da controlada em conjunto Renova… incerteza relevante que pode levantar dúvida significativa quanto à sua capacidade de continuidade operacional." |
| S16914 | Gafisa ITR 3T19 | abstenção | "Não fomos contratados para auditar, revisar… e, portanto, não expressamos opinião ou nenhuma outra forma de asseguração sobre as referidas informações" (comparativos reapresentados) |
| S42396 | Enauta DFP 2019 | continuidade | "…fundamentar nossa opinião.Incerteza relevante relacionada com a continuidade operacionalPrincipais assuntos de auditoria…" (título solto, sem texto) |

## Padrões e correção proposta (não pontuada)

1. **Continuidade de terceiro citada por nome ou pronome** (3 de 5, sistemático).
   - **Onde a regra falha:** o terceiro (controlada em conjunto Renova) é nomeado no título ou em frase anterior. A frase de conclusão diz "da Renova" ou "sua capacidade", e a 2ª ocorrência fica a mais de 400 caracteres do título. Nem `ENT_PROPRIA` nem `ENT_TERCEIRO` casam, e `TERCEIRO_JAN` não tem "controlada em conjunto".
   - **Proposta:**
     - em `TERCEIRO_JAN`, acrescentar `|\bcontrolada em conjunto\b|\bcontrolada (direta|indireta)\b`;
     - em `_continuidade_de_terceiro`, quando nenhuma entidade segue "continuidade operacional", decidir pelo último sujeito nos 700 caracteres anteriores à ocorrência: `\b(a|da|pela) (companhia|entidade|grupo)\b` → própria; `\b(a|da) (controlada|investida|coligada)( em conjunto)?( indireta)?\b` → terceiro.
   - Por inspeção, isso corrige os 3 casos e preserva os casos com sujeito "a Companhia" (Eneva, Paranapanema).
   - **Alcance na população:** a Light tem 7 relatórios relevantes classificados como continuidade de 2015-12 a 2017-09, dentro do período de teste selado, e a Cemig tem 14, de 2018-12 a 2022-03. Pelos casos lidos, devem ser em boa parte o mesmo padrão da Renova, mas isso não foi lido.
2. **Comparativos não revisados com "nenhuma outra forma de asseguração"** (1 caso). A frase "não fomos contratados" foi partida em "S.A.", e `B_FRASE` não cobre "outra". Proposta: trocar `(qualquer|nenhuma) forma de assegur ?acao` por `(qualquer|nenhuma)( outra)? forma de assegur ?acao`.
3. **Título MURGC vazio** (1 caso, artefato de modelo). Proposta: acrescentar a `B_FRASE` o padrão `continuidade operacional ?principais assuntos de auditoria`.

Se forem aplicadas, essas mudanças só reduzem J2a. As eliminações perdidas precisariam ser conferidas nos relatórios que mudarem de classe.

## Veredito

**A regra é utilizável como está no backtest.**
- Ela não perdeu nenhuma eliminação (0/45, limite de 5,7%) e não achou modificação na amostra limpa (0/30, limite de 8,3%).
- O único erro é o excesso: cerca de 10% das eliminações são falsas (11,6% ponderado, limite superior de 19–24%).
- O erro está concentrado em dois emissores grandes (Light e Cemig, por causa da Renova), e parte dele cai no período de teste. Por isso, recomenda-se aplicar a correção 1 antes do teste selado e conferir os relatórios que mudarem de classe.

## Limites

- Um único leitor, sem segunda leitura. O leitor conhecia o código da regra e via o nome da empresa.
- O estrato adversa tem uma só empresa, e o estrato abstenção relevante é minúsculo na população (16 relatórios).
- 58% dos caracteres não foram lidos por inteiro: 29% por omissão de frases-padrão e 29% por truncamento de procedimentos de PAA. Um PAA sobre continuidade poderia passar despercebido. Nenhuma frase com termo de modificação foi truncada, mas houve as omissões-padrão descritas no item 3 do protocolo.
