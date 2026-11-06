# Aprovação de dados J2, 3ª rodada: verificação independente da regra final (leitura cega)

Mede a regra final do J2 (seção 14.10) em amostra nova, lida às cegas. Os 150 relatórios das rodadas 1 e 2 (`aprovacao_j2.csv`, `aprovacao_j2_2.csv`) ficaram fora.

- **Regra:** `classifica_parecer` de `pipeline/congelado/cvm_regra_j2_final.py`, SHA-256 `dffe8879…cf3cfc9`. É igual ao `cvm.py` inteiro conferido no início (2/11). Depois, o `cvm.py` mudou fora do bloco do parecer. O bloco de `# Parecer do auditor` a `# Processamento de um zip` segue com SHA-256 `47ae54f0…4e95`, e os dois hashes são conferidos a cada uso do script.
- **Arquivos:**
  - script: `pipeline/aprov_j2_3.py` (stdlib, semente 20261104);
  - por relatório: `base/aprovacao_j2_3.csv`;
  - tabelas completas: `base/aprov_j2_textos_3/tabelas.md`.
- Nenhum retorno ou desempenho foi calculado.

## Protocolo

1. **Amostra.** Foi sorteada e gravada (`chave.json`) antes de qualquer leitura.
   - **Relevância:** um ISIN da companhia (`eventos.papel`) tem `sessoes_neg_252 ≥ 200` e `vol_medio_63 ≥ 2e6` em `liquidez_mensal`, com `dt_receb ≤ data_ref ≤ dt_receb + 12m`. Esse critério reproduz exatamente a população do pedido.
   - **Estratos:** pelo efeito de `classes_ampliada`.
   - **Sorteio:** no máximo um relatório por empresa e estrato. A exceção é o alerta, que tem só 4 empresas por documento.
   - **Texto:** reclassificar o texto extraído dos zips dá o mesmo resultado da base em 103 de 103.

   | doc | estrato | população (empresas) | amostra (empresas) |
   |---|---|---:|---:|
   | DFP | J2a continuidade | 29 (16) | 29, censo |
   | ITR | J2a continuidade | 96 (23) | 30 (23) |
   | ITR | J2a abstenção | 1 | 1, censo |
   | ITR | trava | 1 | 1, censo |
   | DFP / ITR | J2b | 16 / 65 | 5 / 5 |
   | DFP / ITR | limpo com alerta | 14 / 51 (4 / 4) | 6 / 6 |
   | DFP / ITR | limpo | 2650 / 7793 | 10 / 10 |

2. **Cegamento.**
   - Os textos ficaram em `<ID>.txt` com IDs aleatórios e foram lidos em ordem de ID, num só arquivo (`visor.txt`).
   - A chave só foi aberta depois do selo: `rotulos.json`, sha256 `808662a8907f0e4f0bf35e7f4bd404ad07282542e9399c4fd997667d8d3b5b2b`, 2026-11-03T02:55:57Z (`selo.txt`).
   - Antes do selo, do código da regra o leitor viu só a assinatura e o retorno de `classifica_parecer`, nenhuma expressão regular.
   - O leitor via o nome da empresa no próprio texto.
3. **Visor.**
   - Omite só frases-padrão de responsabilidade sem nenhum termo de modificação: 992 frases, **22,5%** dos caracteres.
   - Trunca em 60 caracteres as frases longas sem termo de modificação: **41,6%** dos caracteres.
   - Ao todo, **64,1%** dos caracteres não foram lidos por inteiro.
   - Nenhuma frase com ressalv, advers, absten, incerteza, continuidade, ênfase, "não expressamos", exceto, dúvida, limitação, "não obtivemos", "não emitimos" ou "não nos foi possível" foi omitida ou truncada. Nisso o visor corrige o desvio da 2ª rodada.
4. **Rótulos (a)–(f)** pela política do autor. Não houve nenhum (a) nem (f).

## Resultados (Wilson 90%; denominadores em relatórios, empresas entre parênteses)

**Efeito (linhas: regra; colunas: leitura)**

| DFP | J2a | ambíguo | J2b | alerta | limpo |
|---|---|---|---|---|---|
| J2a | 27 | 0 | 0 | 1 | 1 |
| J2b | 0 | 0 | 5 | 0 | 0 |
| alerta | 0 | 0 | 0 | 6 | 0 |
| limpo | 0 | 0 | 0 | 0 | 10 |

| ITR | J2a | ambíguo | J2b | alerta | limpo |
|---|---|---|---|---|---|
| J2a | 29 | 0 | 0 | 1 | 1 |
| trava | 0 | 0 | 0 | 1 | 0 |
| J2b | 0 | 0 | 5 | 0 | 0 |
| alerta | 0 | 0 | 0 | 6 | 0 |
| limpo | 1 | 0 | 0 | 0 | 9 |

**Eliminações falsas e perdidas**

| | DFP | ITR | DFP + ITR |
|---|---|---|---|
| eliminações falsas (regra J2a, leitura sem a/b/d) | 2/29 = 6,9% [2,3; 18,8] (2 de 16) | 2/31 = 6,5% [2,2; 17,7] (2 de 24) | 4/60 = 6,7% [3,0; 14,0] (3 de 26) |
| — continuidade | 2/29 (2 de 16) | 2/30 = 6,7% [2,2; 18,3] (2 de 23) | 4/59 = 6,8% [3,1; 14,3] (3 de 25) |
| — abstenção | – | 0/1 [0; 73] | 0/1 |
| — adversa | – | – | sem casos na população nova |
| eliminações perdidas (leitura a/b/d, regra não J2a) | 0/27 = 0% [0; 9,1] (0 de 15) | 1/30 = 3,3% [0,7; 13,6] (1 de 23) | 1/57 = 1,8% [0,4; 7,5] (1 de 25) |
| — continuidade | 0/27 | 1/29 = 3,4% [0,8; 14,1] | 1/56 = 1,8% [0,4; 7,6] |
| — abstenção | – | 0/1 | 0/1 |
| leitura ambígua (f) | 0 | 0 | 0 |
| concordância de efeito | 48/50 = 96,0% | 49/53 = 92,5% | 97/103 = 94,2% [89,1; 97,0] |

- **J2b e alerta:** efeito certo em 10/10 J2b e 12/12 alertas, sem troca entre J2a e J2b.
- **Trava:** o único caso (censo) era alerta na leitura.
- **Ponderado pela população** (censo exato; estratos sorteados por Beta-Jeffreys, IC 90%):
  - eliminações falsas: DFP 6,9% (exato, 2/29); ITR 6,6% [1,9; 17,0]; DFP + ITR 6,7% [3,1; 14,7];
  - regra não J2a com leitura J2a: DFP 0% [0; 17]; ITR 9,9% [1,8; 33,1], o que extrapolaria cerca de 780 relatórios ITR.
- **Ressalva sobre essa extrapolação:** ela vem de 1 caso em 10 no estrato ITR limpo (7.793). A varredura determinística da mesma redação na população relevante inteira acha só 5 relatórios de 2 empresas (abaixo). Por isso, a extrapolação não descreve a população.

## Divergências

| ID | relatório | regra → leitura | trecho |
|---|---|---|---|
| T44575 | Padtec ITR 2T20 | J2a → limpo | "…deixando de existir a incerteza relevante relacionada com a continuidade operacional, objeto de nosso relatório de auditoria sobre as demonstrações contábeis do exercício findo em 31 de dezembro de 2019" |
| T75308 | Recrusul DFP 2021 | J2a → limpo | "alteramos este assunto de incerteza relevante relacionada com a continuidade operacional para ênfase na retomada…"; e "foram por nós examinadas cujo relatório foi emitido… contendo incerteza relevante" |
| T70443 | Cemig DFP 2021 | J2a → alerta | "dúvida significativa quanto à capacidade de continuidade operacional da Renova Energia S.A. e da Madeira Energia S.A." (controlada em conjunto e coligada) |
| T76894 | Cemig ITR 1T22 | J2a → alerta | mesmo texto; a nota não chama Renova e Madeira de controlada ou coligada |
| T34533 | MMX ITR 1T14 | limpo → J2a | "incerteza significativa que levanta dúvida significativa quanto à capacidade de realização dos ativos da Companhia e de liquidação de suas obrigações" (+ "pressuposto de continuidade normal das operações") |
| T80070 | Triunfo ITR 3T16 | trava → alerta | "dúvida quanto: (i) à capacidade de continuidade operacional da ABV" (controlada em conjunto Viracopos, "ABV") |

## Causas e correções propostas (não pontuadas)

- **P1. Relatório anterior ou incerteza extinta** (Padtec, Recrusul 2021). Proposta:
  - acrescentar a `B_FRASE`: `|(relatorio|parecer)( de auditoria)? (foi|foram) emitid|foram por nos (auditad|revisad|examinad)|alteramos (este|esse) assunto de incerteza`;
  - acrescentar a `NEG_CONT`, na alternância externa: `|(deixando|deixou|deixa|deixam|deixaram) de existir a`.
- **P2. Terceiro nomeado** (Cemig, ABV), resíduo do padrão da rodada 2.
  - **Onde a regra falha:** "da companhia" aparece de passagem ("suporte financeiro… da companhia") e vira o último sujeito. Assim a regra decide "própria" mesmo com um nome de outra entidade depois de "continuidade operacional da".
  - **Proposta:** se nenhuma ocorrência casa `ENT_PROPRIA` e os nomes após "continuidade operacional d[ao]" (fora pronomes e `ENT_TERCEIRO`) não são do nome da companhia, decidir pelo nome:
    - "terceiro", se cada nome foi apresentado nos 2.000 caracteres anteriores como `\b(controlada|investida|coligada)( em conjunto)?( (direta|indireta))?( nao controlada)?\s+(NOME)` ou como `\b(controlada|investida|coligada)[^"()]{0,80}\(?\s*"(NOME)"`;
    - "ambíguo" (trava), caso contrário.
- **P3. Redação antiga ou alternativa de continuidade** (MMX, Recrusul 2024–25). Proposta: aceitar como segundo termo, só na leitura ampliada, `capacidade de realizacao (de seus|dos) ativos|continuidade normal d[ao]s (operacoes|negocios)` junto de "incerteza relevante/significativa" (janela de 400).

**Alcance medido** (proposta aplicada em memória à cópia congelada, sobre toda a população relevante; `aprov_j2_3.py alcance`): mudam **10 relatórios de 5 empresas**, todos conferidos no trecho.

- **J2a → não J2a (4):**
  - Cemig DFP 2021 → alerta;
  - Cemig ITR 1T22 → trava;
  - Padtec ITR 2T20 → limpo;
  - Recrusul DFP 2021 → limpo.
- **Limpo → J2a (5):**
  - MMX DFP 2013, ITR 3T13 e ITR 1T14, dentro do período de teste selado;
  - Recrusul DFP 2024 e 2025: "Incerteza relevante sobre a continuidade das atividades operacionais", que também são eliminações perdidas pela regra atual.
- **Trava → alerta (1):** Triunfo ITR 3T16.

Os erros não são sistemáticos: cada padrão afeta 1 ou 2 emissores. P2 é a continuação do problema Renova, agora com a coligada Madeira.

## Veredito

**A regra é utilizável como está.**
- As eliminações falsas ficam em 6,7% (4/60; 3 empresas), abaixo dos 10% da rodada 2.
- As eliminações perdidas são 1/57 (1,8%; limite 7,5%). Na população, a redação perdida aparece em só 5 relatórios de 2 empresas (MMX e Recrusul).
- O efeito de J2b e de alerta está certo em todos os casos.

Recomenda-se aplicar P1–P3 antes do teste selado. São 10 relatórios, já listados e conferidos, e 3 deles (MMX) caem no período de teste.

## Limites

- Leitor único, que via o nome da empresa e conhecia o desenho dos estratos (não os IDs).
- Não há adversa na população nova. Abstenção e trava têm 1 caso cada.
- Do texto, 64% não foi lido por inteiro (frases sem termo de modificação). Um PAA sobre continuidade sem a palavra "continuidade" passaria despercebido.
- O estrato limpo ITR (7.793 relatórios) tem n = 10, por isso o intervalo ponderado de perdidas é largo.
