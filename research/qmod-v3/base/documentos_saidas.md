# Documentacao das saidas da B3 (2019-2026)

Gerado a partir de `reconciliar_saidas_lista.csv` (55 empresas). Dados detalhados em `documentos_saidas.csv` (58 linhas: 55 empresas + linhas extras por classe/opcao: Inter BIDI11 vs BIDI3/4; Atacadao classes A, B, C).

## Contagem por tipo e confianca

Confianca da empresa = a menor entre suas linhas.

| tipo | empresas | alta | media | baixa |
|---|---|---|---|---|
| opa_dinheiro | 16 | 9 | 7 | 0 |
| incorporacao_acoes | 17 | 4 | 12 | 1 |
| incorporacao_mista | 15 | 3 | 11 | 1 |
| incorporacao_dinheiro | 1 | 0 | 1 | 0 |
| troca_por_bdr | 3 | 1 | 2 | 0 |
| falencia_liquidacao | 1 | 0 | 1 | 0 |
| outro | 2 | 1 | 1 | 0 |
| **total** | **55** | **18** | **35** | **2** |

Criterio: alta = documento oficial (resumo do edital B3, circular B3, comunicado da companhia) traz o numero; media = noticia que cita o numero, ou documento oficial com o preco-base mas valor final pago so em noticia (Wilson Sons, Serena, Neogrid, Neoenergia, Eletromidia); baixa = indireto.

## Casos com opcoes ou diferencas entre classes

- Clear Sale (CLSA3): 3 opcoes (R$10,56 a vista; mesmo valor em BDRs; R$10,03 + R$0,53 em BDRs + R$1,25 retido no 5o ano). Opcao padrao nao encontrada.
- Atacadao (CRFB3): classe A R$8,50 em dinheiro; B R$4,25 + BDRs Carrefour; C 100% BDRs. Valores iniciais (R$7,70/3,85) foram alterados em 2025-04-03. Relacao final de acoes das classes B e C nao encontrada. Padrao nao encontrado.
- AES Brasil (AESB3): (1) 90% acoes Auren + R$1,15 (padrao); (2) 50/50; (3) 100% dinheiro R$11,55.
- Boa Vista (BOAS3): 3 opcoes (R$8,00 dinheiro; R$7,20 + 0,0008 BDR; acoes Equifax do Brasil + dinheiro).
- Smiles (SMLS3): 2 opcoes (R$5,11 + 0,6601 GOLL4; R$18,51 + 0,1650 GOLL4); padrao nao encontrado.
- Dommo (DMMO3): eleicao acoes da OPCO ou resgate em dinheiro; padrao nao encontrado.
- Inter (BIDI11, BIDI3/BIDI4): BDR (padrao) ou cash-out com rateio; relacoes diferentes por classe (units, ON, PN).
- Magnesita (MAGG3): tratamento igualitario (R$19,85 + 0,1998 RHI) ou dinheiro R$35,56; remanescentes pelo maior valor.
- Americanas (LAME3/LAME4), Blue Tech (BLUT3/BLUT4), CESP (CESP3/5/6): classes com cotacoes distintas; relacao unica documentada para Americanas; Blue Tech sem valor de saida.
- Terra Santa (TESA3): incorporacao com segregacao previa dos ativos fundiarios em LAND3 (duas relacoes, SLCE3 e LAND3).
- Gol (GOLL54): OPA so de preferenciais; ordinarias nao cobertas na fonte lida.
- Americanas, Mosaico, Linx, Fibria: sem opcao, mas consideracao composta (dinheiro + acoes/BDR/bonus).

## Checagem de preco com divergencia acima de 15%

- Magnesita MAGG3: fechamento 59,40 vs dinheiro puro 35,56 = 1,67 (opcao em dinheiro e a menor; a de troca inclui RHI, nao verificavel no precos.sqlite).
- CESP (CESP3/5/6): razao 0,23. O primeiro fechamento de AURE3 (16,40) e incompativel com o valor atribuido de R$27,93 por CESP; possivel ajuste societario nao documentado. Linha marcada baixa.
- AES Brasil AESB3, opcao 3 (dinheiro R$11,55): razao 0,70 (referencia da Auren acima do mercado). Opcao 1 reconcilia (0,991).
- Focus (POWE3): total reconcilia (1,065), mas so a parte em acoes explica 1/4,8 do fechamento (caixa domina).
- Observacao: BR Properties 1,139 e Terra Santa 0,892 ficam dentro de 15%. BRF 1,069, Natura 1,060, Santos Brasil 1,060 dentro do limite.

## Empresas nao documentadas ou documentadas so parcialmente

Nenhuma ficou totalmente `nao_encontrado`. Limites:

- CESP (baixa) e Brisanet (baixa): relacao de troca indireta/inconsistente; Brisanet sem relacao no documento (precos implicam 1:1).
- Blue Tech (falencia_liquidacao): sem valor de saida.
- Rossi Residencial (outro): nao houve saida; registro suspenso pela CVM, empresa em recuperacao judicial.
- Precos de resgate compulsorio nao encontrados: EDP Brasil, Eletropaulo, Multiplus, Neoenergia; Wilson Sons e Serena so em manchete.
- Datas de liquidacao/credito nao encontradas para varias incorporacoes (Hering, Sul America, Pardini, Boa Vista, EDP, Sinqia, Enauta, Clear Sale, Atacadao, BRF, Gol).
- Relacao do Atacadao (B e C, final) e ajuste final da relacao do Banco Pan (comunicados de 2025-12-15 e 2025-12-22) nao lidos.
- Circulares B3 inacessiveis: JBS OC 004-2025-VPE e Atacadao OC 048/059-2025 (erro de download).

## Contradicoes com o input

- Motivo "CANCELAMENTO VOLUNTARIO" que foi, na verdade, incorporacao/combinacao: Linx, Terra Santa, Hering, Notre Dame, Mosaico, Inter, Dommo, Pardini, Modal, Boa Vista, Sinqia, Clear Sale, Atacadao, Banco Pan, Petz. Foram OPA: Eletromidia, Wilson Sons, Neogrid, T4F, Cielo.
- `ultimo_fech`/ticker de papel antigo ou classe diferente: Somos (unit ABRE11), Eletropaulo (ELPL4), Alper (BRIN3), Modal (unit MODL11), Sinqia (SNSL3), Blue Tech (1,36 nao bate), Zamp (BKBR3 de 2022; atual ZAMP3), Gol (GOLL4 de 2025-06-11; negociou como GOLL54 ate 2026-03-27, ISIN diferente).
- Rossi: "parou de negociar" e suspensao de registro, nao saida.
- Registros nao cancelados no cadastro mas com saida real: JBS (BDR), BRF (incorporada por Marfrig), Serena e Neoenergia (conversao para categoria B + resgate), Santos Brasil.

## Ressalvas metodologicas

- Citacoes passaram por WebFetch (extracao por modelo): podem ser parafrases, nao texto literal; as marcadas como tal nas notas devem ser conferidas na fonte.
- Os fatos relevantes oficiais estao no RAD (CVM), que nao foi acessado por restricao do robots.txt. Protocolos IPE vieram de `v_ipe` em `cadastro.sqlite`, apenas para localizacao.
- Nenhum retorno foi calculado. A razao em `checagem_preco` e fechamento antigo / (dinheiro + relacao x fechamento do adquirente), no mesmo dia ou no primeiro pregao disponivel.
