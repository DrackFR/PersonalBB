# Envio de ordens pelo PersonalBB: regulação e estrutura de mercado

Pesquisa feita em 2026-11-02. Ângulo: o que a CVM e a B3 exigem, como funcionam o mercado fracionário, as units e os FIIs, se o Open Finance permite iniciar ordens, e quem responde por ordens erradas.

Escopo: mercado à vista da B3 (ações em lote padrão e fracionário, units, FIIs), investidor pessoa física residente, por corretora brasileira.

## Como ler as etiquetas

| Etiqueta | Significado |
|---|---|
| **[O]** | Fonte oficial lida na íntegra. |
| **[S]** | Página oficial (CVM, B3, BSM, corretora) vista só como trecho de busca. |
| **[T]** | Terceiro: imprensa, blog, escritório de advocacia, fórum. |
| **[N]** | Não verificado nesta sessão. Vem de conhecimento prévio ou de inferência e precisa ser confirmado. |

## Limitações desta pesquisa

- **Sites inacessíveis.** O sandbox bloqueou `conteudo.cvm.gov.br`, `b3.com.br`, `openfinancebrasil.org.br` e `openbanking-brasil.github.io`. Por isso nenhum PDF da CVM nem da B3 foi lido por inteiro: tudo o que vem deles é [S].
- **Leitura completa só do Open Finance.** A única fonte lida na íntegra foi o repositório oficial de especificações do Open Finance Brasil no GitHub, marcada [O].
- **Busca interrompida.** A cota de buscas web, compartilhada entre os agentes, acabou no meio do trabalho. Ficaram **sem pesquisa própria**:
  - tipos de ordem e validade no PUMA;
  - túneis de preço e leilões por oscilação;
  - tributação;
  - Resolução CVM 30 (suitability);
  - fase de portabilidade do Open Finance.

  Esses pontos aparecem como [N] ou como "não encontrado".

---

## 1. CVM: Resolução 35/2021 e orientações correlatas

### 1.1 Base normativa

- **O que a RCVM 35 regula [S].** A intermediação de operações com valores mobiliários em mercados regulamentados. Está em vigor desde 01/07/2021, junto com as RCVM 36 e 37, e substituiu a ICVM 505.
  - https://conteudo.cvm.gov.br/cvm_institucional/export/sites/cvm/legislacao/resolucoes/anexos/001/resol035.pdf
  - https://okai.com.br/documento/2021-05-26/resolucao-cvm-35
- **Definição de "ordem" [S].** "ato prévio pelo qual o cliente determina que um intermediário negocie ou registre operação com valor mobiliário em seu nome e nas condições que especificar".
- **Canais de envio [T].** Um resumo de terceiro diz que a ordem pode chegar por telefone, por escrito (inclusive e-mail ou mensagem) ou por "sistemas eletrônicos de negociação de acesso direto ao mercado (DMA)".
- **Mudanças da RCVM 134/2022 [S].** Ela alterou a RCVM 35:
  - quando há ordens concorrentes, a prioridade é cronológica, salvo regra da entidade administradora aprovada pela CVM;
  - o intermediário passou a ter **dever de melhor execução**, e a CVM não impôs roteamento automático entre ambientes.
  - https://conteudo.cvm.gov.br/cvm_institucional/export/sites/cvm/legislacao/resolucoes/anexos/100/resol134.pdf

### 1.2 Acesso direto ao mercado (art. 16 da RCVM 35)

O art. 16 trata do intermediário que recebe ordens por sistemas eletrônicos de acesso direto ao mercado. Segundo o ofício-circular SMI que o interpreta [S]:

- **§1º, II:** o intermediário deve **monitorar a exposição de cada cliente durante o pregão**, porque a volatilidade pode levar a posição além das garantias depositadas. Pode impedir que a posição cresça ou reduzir e zerar a posição compulsoriamente.
- **§2º:** ordens que excedam os **limites operacionais** fixados pelo intermediário para cada cliente devem ser rejeitadas.
- **Outros dispositivos citados:** art. 33, I (integridade do mercado) e art. 31 (boa-fé e melhor interesse do cliente).
- URL: https://conteudo.cvm.gov.br/cvm_institucional/export/sites/cvm/legislacao/oficios-circulares/smi/anexos/ocsmi0421.pdf
- **Ressalva:** o número do ofício (4/2021) e o assunto vêm do nome do arquivo e do trecho de busca. O texto integral não foi lido.

A minuta da audiência SDM 05/2018, que originou a RCVM 35, já previa o mesmo [S]:

- ordens por sistemas de DMA (art. 15, §1º, I, na numeração da minuta);
- rejeição de ordens acima dos limites operacionais (§2º);
- supervisão dessas operações pela entidade autorreguladora, a BSM.
- https://conteudo.cvm.gov.br/export/sites/cvm/audiencias_publicas/ap_sdm/anexos/2018/sdm0518Edital_com_minuta.pdf

### 1.3 Robôs, algoritmos e plataformas de terceiros

É a orientação mais próxima do caso do PersonalBB.

**Ofício-Circular 6/2020/CVM/SMI**, de 18/08/2020, em vigor desde 01/09/2020 [S/T]. Trata da relação entre intermediários e **plataformas de negociação de terceiros conectadas ao OMS** da corretora.

- **Objetivo:** "alertar para responsabilidades, gestão de riscos e diligências dos intermediários".
- **Comunicação à CVM:** irregularidades detectadas no monitoramento dessas plataformas devem ser comunicadas à CVM (art. 32, IV, da ICVM 505, hoje RCVM 35).
- **Consultas:** a CVM respondeu às consultas sobre o ofício pelo **Ofício Circular 241/2020/CVM/SMI**, de 19/10/2020 [S].
- **Diligências citadas pela BSM e pela B3 [S]:**
  - contratos com a plataforma que garantam à corretora acesso aos dados que ela processa ou armazena;
  - monitoramento do volume de ordens vindas de plataformas de terceiros, com testes periódicos de estresse;
  - se a plataforma oferece **algoritmos de automação de ordens**, testes e comunicação aos investidores **antes do uso em produção**;
  - verificar se a plataforma oferece ambiente para criar e testar algoritmos.
- URLs:
  - https://legismap.com.br/conteudos/artigos-e-noticias/cvm-divulga-orientacoes-a-intermediarios-sobre-plataformas-de-negociacao-de-terceiros
  - https://www.b3.com.br/data/files/CC/73/7D/5C/6F475710DFA44257AC094EA8/CE%20004-2020%20PRE%20com%20anexos%20Interpreta%C3%A7%C3%A3o%20sobre%20os%20Of%C3%ADcios%20Circulares%203-2020-CVM-SMI.pdf

**Ofício-Circular 3/2020/CVM/SMI**, lido junto com o 6/2020, trata de SLA e canais alternativos [S]. As corretoras devem divulgar aos investidores:

- a latência esperada das plataformas;
- os procedimentos em caso de instabilidade, indisponibilidade ou latência acima do esperado;
- o tempo de atendimento dos canais alternativos.

Devem também ter controles que garantam esse SLA.

**Ainda em vigor depois da RCVM 35 [S].** O Comunicado Externo B3 **005/2021-PRE**, de 05/08/2021, a pedido da BSM, lista os "elementos mínimos" que a BSM observará para cumprir a RCVM 35 e os Ofícios 3/2020 e 6/2020. Entre eles está um **SLA com a latência máxima de processamento de ordens**, "quer se trate de sistemas próprios ou contratados pelo participante junto a terceiros".
- https://www.b3.com.br/data/files/0F/57/9A/27/5281B71007F75EA7DC0D8AA8/CE%20005-2021-PRE%20%20CE%20+%20ANEXO_Elementos%20m%C3%ADnimos%20a%20serem%20observados%20pela%20BSM%20para%20o%20cumprimento%20dos%20Of%C3%ADcios%20Circulares%20(P)%20_.pdf

**Robôs e gestão [T].** Um texto cita o Ofício-Circular 2/2019/CVM/SIN sobre robôs "black box/grey box", mas o trecho estava truncado. Não usar sem conferir.

### 1.4 Orientação da CVM sobre APIs de ordens para varejo

**Não encontrado.** Nenhum ofício ou norma da CVM trata especificamente de API pública de corretora para pessoa física enviar ordens. O enquadramento existente é este:

- RCVM 35, art. 16: DMA, limites e monitoramento;
- Ofício 6/2020: plataformas de terceiros conectadas ao OMS;
- Ofício 3/2020: SLA.

Achados de 2026, que só tangenciam o tema [S/T]:
- Ofício-Circular **2/2026/CVM/SMI**: negociação secundária de renda fixa por sistemas próprios dos intermediários. Reafirma que "não afasta a incidência integral das obrigações previstas na RCVM 35".
- Ofício-Circular **4/2026/SMI**: delegações de intermediários.
- https://www.compliasset.com/alerta/cvm-orienta-uso-de-sistemas-na-negociacao-de-renda-fixa/
- https://capitalaberto.com.br/regulacao/2026/10/cvm-muda-sistema-de-intermediarios-e-exige-novas-delegacoes

### 1.5 Suitability

Não pesquisado (a cota de buscas acabou). Pelo conhecimento prévio [N]:

- a regra de adequação é a **Resolução CVM 30/2021**;
- ela vale para recomendações e para o produto contratado, qualquer que seja o canal;
- o software do usuário não muda o dever da corretora;
- se o perfil estiver desatualizado ou o produto for inadequado, a corretora pode exigir declaração ou bloquear.

Confirmar no texto da RCVM 30.

---

## 2. B3 e BSM: DMA, PQO, risco pré-negociação, identificação

### 2.1 Modelos de DMA

A B3 tem quatro modelos de acesso direto [S]:

| Modelo | Como funciona |
|---|---|
| DMA 1, tradicional | Patrocinado pela corretora, pela infraestrutura e pelo OMS dela. |
| DMA 2 | Via provedor de DMA. |
| DMA 3 | Conexão direta do cliente, a "Conexão Direta Patrocinada". |
| DMA 4 | Co-location no data center da B3. |

- **Modelo usado no varejo [T].** Home broker e plataformas como Profit, MT5 e Tryd usam DMA 1 ou DMA 2. Os modelos 3 e 4 servem a estratégias sensíveis a latência (HFT), e uma matéria antiga diz que "não interessam às pessoas físicas".
- **Ofício 063/2017-DP, novos modelos a partir de 13/11/2017 [S].** Define DMA como modelo usado por um cliente, sob responsabilidade de um participante, para enviar ordens com a conta do cliente conectando-se pelo PUMALink, no co-location ou em outro data center.
  - https://www.b3.com.br/en_us/non-resident-investor/how-to-get-connected-bm-fbovespa/direct-market-access-dma.htm
  - https://www.b3.com.br/data/files/0E/A0/7B/EA/85A8591029BEEC39AC094EA8/Manual%20de%20Acesso%20a%20Infraestrutura%20Tecnologica%20da%20B3.pdf
  - https://www.b3.com.br/data/files/7C/E1/D9/19/8E20F5104DB44FE5790D8AA8/OC%20063-2017-DP-Ambientes%20de%20Negocia%C3%A7%C3%A3o%20da%20B3%20%E2%80%93%20Novos%20Modelos%20de%20Conectividade%20e%20Autoriza%C3%A7%C3%B5es%20de%20Servi%C3%A7os%20via%20Co-location.pdf
  - https://www.b3.com.br/data/files/09/66/68/86/DF99D710C8F297D7AC094EA8/Contrato%20de%20Acesso%20Direto%20via%20conexao%20direta%20B3.pdf
- **Responsabilidade no DMA [S].** Num relatório da CVM (processo 7178, por volta de 2010–2011):
  - a corretora pode alterar ou cancelar ordens enviadas por DMA e bloquear o acesso direto do cliente;
  - oferecer DMA exige gestão de risco pré-negociação;
  - a bolsa pode suspender o acesso de qualquer cliente por razão prudencial.
  - https://conteudo.cvm.gov.br/export/sites/cvm/decisoes/anexos/0007/7178-1.pdf
- **Custos.** Tarifas de DMA para pessoa física não foram encontradas.
  - Co-location: o mesmo relatório da CVM (2011) cita R$ 10 a 15 mil por mês por meio rack [S]. Valor desatualizado.
  - A política comercial vigente é a v3.3, de 15/01/2023 [S]. Não foi lida.
  - https://www.b3.com.br/data/files/3E/03/2D/39/558C38101E311E28AC094EA8/Politica%20Comercial%20Colocation_PT_2022%20v3%20Abril22.pdf

### 2.2 Controle de risco pré-negociação: o LiNe

- **Obrigação [S].** Pelo Manual de Procedimentos Operacionais (MPO) de Negociação da B3, os participantes devem usar ferramenta de risco pré-negociação, definindo limites e monitorando o uso conforme parâmetros da B3. Há versão do MPO vigente desde 16/03/2026.
- **LiNe EntryPoint [S].** Serve para a corretora limitar clientes com **DMA modalidades 3 e 4** ou classificados como "heavy users". O LiNe Trading 5.0 fica ligado ao PUMA e exige certificação.
- **Cálculo do risco [S].** O risco pré-negociação do comitente é o máximo entre o risco de execução e o de liquidação (nota técnica do LiNe).
- **Consulta por API [S].** O Comunicado Externo **044/2025-VNC** criou a consulta do consumo dos limites do LiNe **por API para clientes finais**, em beta desde 11/08/2025, por meio das corretoras.
- **Novas métricas [S].** O Comunicado Externo **028/2026-VNC** acrescenta duas métricas à central Trading a partir de 15/06/2026, entre elas uma "Banda de Rejeição por Preço de Compra".
- URLs:
  - https://b3.com.br/pt_br/solucoes/plataformas/puma-trading-system/para-participantes-e-traders/ferramentas-para-traders/risco-pre-negociacao-line/
  - https://www.b3.com.br/data/files/64/14/FF/0A/7AB889100A29E189AC094EA8/CE%20044-2025-VNC%20NOVO%20SERVICO%20IMERCADO%20LANCAMENTO%20DA%20CONSULTA%20DE%20CONSUMO%20DOS%20LIMITES%20DO%20SISTEMA%20DE%20PRE%20NEGOCIACAO%20LINE%20POR%20API_PT.pdf
  - https://www.b3.com.br/data/files/A7/06/54/A3/4ECAE91064BF82E9AC094EA8/CE%20028-2026-VNC%20NOVAS%20METRICAS%20TRADING%20BRPC%20E%20BRPV_PT.pdf
  - https://b3.com.br/data/files/BA/76/80/2C/0782591029BEEC39AC094EA8/NotaTecnica%20Monitoramento%20de%20Limites%20Atribuidos%20LiNe_v07.pdf

### 2.3 PQO e certificação de software

- **Requisitos técnicos [S].** O PQO define, nos seus roteiros, os requisitos técnicos de conexão segura. O Ofício 113/2021-PRE incluiu no Roteiro Básico (item 130.1) um requisito de **latência interna da ordem**, em vigor desde 01/01/2022.
  - https://www.b3.com.br/data/files/55/97/EA/77/8990C710125B4AB7DC0D8AA8/OC%20113-2021%20PRE%20Atualiza%C3%A7%C3%A3o%20do%20Roteiro%20B%C3%A1sico%20%E2%80%93%20Programa%20de%20Qualifica%C3%A7%C3%A3o%20Operacional%20(PQO)%20Port.pdf
- **Testes de conectividade [S].** O participante "promove a execução de testes de conectividade de suas plataformas eletrônicas contratadas de terceiros" e a participação dos clientes nesses testes.
- **Certificação de software [S].** Softwares de negociação conectados à B3 precisam ser **certificados pela B3** e recertificados a cada alteração material (MPO).
- **Identificação no Logon [S].** Desde 05/02/2018, a B3 exige nome e versão do software no **Logon FIX** e rejeita Logon sem essa informação (OC 010/2017-DO).
  - Vale para participantes, provedores de solução e comitentes conectados ao PUMA.
  - Identifica a **aplicação**, não cada ordem.
  - https://www.b3.com.br/data/files/12/77/60/7C/8A6FD510314F2FD5790D8AA8/OC%20010-2017-DO_Altera%C3%A7%C3%A3o%20de%20Mensageria%20FIX%20%E2%80%93%20Identifica%C3%A7%C3%A3o%20de%20Solu%C3%A7%C3%A3o%20(n%C3%A3o%20enviado).pdf
- **Consequência para o PersonalBB [N, inferência].** Um software de usuário final que **não** se conecta diretamente ao PUMA, e sim a uma plataforma ou ponte já certificada da corretora (MT5, ProfitDLL, API da corretora), não passa por certificação na B3. Quem certifica é o OMS ou a plataforma da corretora. Conectar-se direto ao EntryPoint (DMA 3/4) exigiria certificação e patrocínio.

### 2.4 Identificação de ordens algorítmicas

- **Não encontrado.** Nenhuma exigência da B3 ou da CVM de marcar ordem a ordem se ela é algorítmica, no mercado à vista e para varejo.
- **O que existe [S]:**
  - identificação do software no Logon FIX (2.3);
  - a **Política de Controle de Mensagens de Otimização de Performance de Algoritmos** (OC 001/2021-VNC), com throttle por sessão FIX e redução de 50% por 5 dias após 3 a 5 violações;
  - a Nota de Orientação da BSM sobre **monitoramento da origem do registro de ordens e operações** (CE 010/2022-PRE), para participantes que oferecem plataformas eletrônicas. Pelo título, trata de rastrear de onde vem cada ordem (IP, dispositivo); o conteúdo não foi lido;
  - o campo opcional **"Trading sub-account"** no EntryPoint (CE 003/2025-VNC), para gestão de risco. Não é marcação de algoritmo.
- URLs:
  - https://www.b3.com.br/data/files/EA/B5/8A/C9/E1CAA71011727AA7AC094EA8/OC%20001-2021-VNC%20Pol%C3%ADtica%20de%20Controle%20de%20Mensagens%20de%20Otimiza%C3%A7%C3%A3o%20de%20Performance%20de%20Algoritmos%20de%20Negocia%C3%A7%C3%A3o_versao%20final.pdf
  - https://www.b3.com.br/data/files/26/45/34/00/3B222810C493CD08AC094EA8/CE%20010-2022%20PRE%20+%20ANEXO%20-%20Nota%20de%20Orienta%C3%A7%C3%A3o%20sobre%20monitoramento%20da%20origem%20do%20registro%20de%20ordens%20e%20opera%C3%A7%C3%B5es%20(PT).pdf
  - https://b3.com.br/data/files/9C/90/36/EE/A68B491029BEEC39AC094EA8/CE%20003-2025-VNC%20Nova%20Entidade%20de%20Risco%20-EntryPoint%20Fix%20e%20Bin%C3%A1rio_PT.pdf
- **Na prática [S/T, de `corretoras.md`].** As corretoras impõem limites próprios aos robôs. Exemplo: a central de ajuda da Modalmais para MT5 DMA4 fala em no máximo 10 ordens por segundo e bloqueio após 3 rejeições seguidas.

---

## 3. Mecânica do que o PersonalBB quer negociar

| Item | O que foi encontrado | Etiqueta / URL |
|---|---|---|
| **Lote padrão** | Ações negociam em múltiplos de **100**. | [T] https://www.infomoney.com.br/?p=1983024 |
| **Fracionário** | Quantidades de **1 a 99**, código com sufixo **F** (PETR4F). Segundo executivo da B3, as regras são as do lote padrão, salvo o tamanho do lote e o "F". **Livro de ofertas próprio**: o preço pode diferir do lote padrão. O "F" só existe na negociação; na custódia a ação aparece sem ele. | [T] infomoney (citando a B3); [T] https://www.serasa.com.br/blog/como-comprar-fracoes-de-acoes/ |
| Fracionário: valor mínimo | Sem valor mínimo de entrada; incidem taxas da corretora e da B3. Juntando 100 ações, dá para vender no lote padrão. | [S] https://borainvestir.b3.com.br/glossario/acao-fracionada/ ; [T] investnews |
| Fracionário: horário | **Mesmo horário do lote padrão.** | [T] várias fontes de imprensa |
| Fracionário: leilões e formação de preço | Regras específicas de leilão ou fixing do fracionário **não encontradas**. O glossário da B3 diz que, **em leilão, só se aceitam ordens com preço limite**; não ficou confirmado que valha igual no fracionário. | [S] https://borainvestir.b3.com.br/glossario/leilao-de-acoes/ |
| **Units** | Certificados que agrupam ações de classes diferentes da mesma companhia. **TAEE11 = 1 TAEE3 + 2 TAEE4**. **KLBN11 = 1 KLBN3 + 4 KLBN4**; existem **TAEE11F** e **KLBN11F**. O lote padrão de **100 units** não foi confirmado em fonte oficial nesta sessão; o mais provável é que siga a regra das ações. A forma jurídica ("certificado de depósito de ações") não foi confirmada. | [T] https://www.suno.com.br/acoes/taee11 ; [T] https://investidor10.com.br/conteudo/acoes-da-klabin-klbn11-como-investir-e-quais-os-riscos-122300/ ; [T] https://brapi.dev/quote/TAEE11F ; [N] lote de 100 |
| **FIIs** | **Lote padrão de 1 cota** (comunicados da B3 sobre listagem de LLAO11 e HGFF11). Por isso **não há mercado fracionário de FII**; um ticker como "XPML11F" não existe [N, inferência]. Ticker termina em 11. | [S] https://www.b3.com.br/pt_br/noticias/cotas-do-fii-bs2-passam-a-ser-negociadas-na-b3.htm ; [T] maisretorno |
| **Horário desde 03/11/2026** | Pelo **OC 050/2026-VNC**, de 13/10/2026: negociação **10h00 às 17h55**, call de fechamento até **18h00**. **Sem after-market para ações**, exceto em datas de vencimento de opções indicadas no ofício. Fracionário no mesmo horário. A pré-abertura (9h45 às 10h00 em grades antigas) não foi confirmada para a grade nova. **Conflito:** a Suno fala em encerramento às 18h45; não confirmado. | [T] https://www.jornaldocomercio.com/economia/2026/10/1268516-b3-amplia-horario-de-negociacao-ate-17h55-a-partir-de-3-11-com-fim-do-horario-de-verao-nos-eua.html ; [S] https://www.b3.com.br/data/files/99/B7/82/67/8A631A103BBB511AAC094EA8/OC%20050-2026-VNC%20NOVOS%20HORARIOS%20DE%20NEGOCIACAO_PT.pdf |
| **Horário de 09/03 a 31/10/2026** | Pelo **OC 005/2026-PRE**: negociação 10h00 às 16h55, call 16h55 às 17h00, **after-market 17h30 às 18h00**. A B3 muda a grade duas vezes por ano, com o horário de verão dos EUA e da Europa, e o **after-market ora existe, ora não**. O terminal não deve fixar horários no código. | [T] https://renovainvest.com.br/blog/horario-da-bolsa-quando-abre-e-fecha-o-pregao-na-b3/ ; [S] https://www.b3.com.br/data/files/E3/B2/C2/12/BC09C910F37907C9AC094EA8/OC%20005-2026%20PRE%20NOVOS%20HORARIOS%20DE%20NEGOCIACAO_PT.pdf |
| **Tipos de ordem e validade** | **Não verificado nesta sessão** (a cota de buscas acabou). Pelo conhecimento prévio, o PUMA aceita no à vista ordem limitada, a mercado, stop-limit e "a mercado com proteção", com validades do dia, até cancelar (VAC) e até uma data (VAD). Na prática, cada corretora expõe só parte disso. O ProfitDLL expõe mercado, limitada e stop-limit [T, de `plataformas.md`]. | [N] |
| Túneis de preço e leilão por oscilação | Não pesquisado. | — |
| **Símbolos fracionários nas APIs** | O MT5 Swing Trade da Genial usa o sufixo "F" [S, de `plataformas.md`]. O Open Finance consolida o fracionário no ticker do lote padrão (seção 4) [O]. Nas demais corretoras e pontes, não verificado. | ver `plataformas.md` e `corretoras.md` |

**Implicações para o terminal [N, inferência].** O roteador de ordens deve:

1. escolher entre `PETR4` (múltiplos de 100) e `PETR4F` (1 a 99) e dividir a ordem quando ela tiver as duas partes (ex.: 250 vira 200 em PETR4 + 50 em PETR4F);
2. **não** gerar sufixo F para FIIs;
3. usar só ordens limitadas em leilões;
4. ler a grade horária de uma fonte atualizável.

---

## 4. Open Finance Brasil: dá para iniciar compra ou venda de investimentos?

**Resposta: não.** Nenhuma API publicada permite iniciar ordens de investimento. As APIs de investimentos são **só leitura** (compartilhamento de dados).

- **API Variable Incomes v1.3.0 [O].** É do repositório oficial `OpenBanking-Brasil/openapi` e se descreve como "API de informações de operações de Renda Variável Open Finance Brasil – **Fase 4**".
  - **Todos os endpoints são `GET`:** `/investments`, `/investments/{id}`, `/balances`, `/transactions`, `/transactions-current`, `/broker-notes/{brokerNoteId}`.
  - **Escopo:** ações à vista **ON/PN/UNIT**, **FII listado**, FIAGRO listado, ETFs, direitos e recibos de subscrição.
  - **Lote padrão e fracionário:** "Compartilhamento considera lote padrão e fracionário, entretanto [...] as informações são consolidadas via ticker do lote padrão".
  - **Defasagem:** D-1, podendo chegar a D-2.
  - **Fora do escopo:** posição de aluguel de ações; FII e FIAGRO negociados em balcão.
  - https://github.com/OpenBanking-Brasil/openapi/tree/main/swagger-apis/variable-incomes
  - https://raw.githubusercontent.com/OpenBanking-Brasil/openapi/main/swagger-apis/variable-incomes/1.3.0.yml
- **API Investments v1.0.1 [O].** São dados abertos de produtos (`opendata-investments`). Também **só `GET`**: `/funds`, `/bank-fixed-incomes`, `/credit-fixed-incomes`, `/variable-incomes`, `/treasure-titles`.
  - https://raw.githubusercontent.com/OpenBanking-Brasil/openapi/main/swagger-apis/investments/1.0.1.yml
- **As 39 famílias de API [O].** Nenhuma pasta de `swagger-apis` sugere iniciação de investimento. As de iniciação (`payments`, `automatic-payments`, `enrollments`) são de pagamentos (Pix). O conteúdo das outras não foi aberto, só os nomes.
  - https://github.com/OpenBanking-Brasil/openapi/tree/main/swagger-apis
- **Planos para 2026.** Nenhum plano de "iniciação de transação de investimento" foi encontrado.
  - O agente de `corretoras.md` registrou [T] que a **portabilidade de investimentos** foi adiada para 02/01/2026. Portabilidade é transferência de custódia entre instituições, não compra e venda. Não verificado por mim.
- **Limitação prática [N].** Só instituições participantes autorizadas recebem dados do Open Finance. Um app pessoal como o PersonalBB não pode ser receptor direto, mesmo só para ler a posição.

---

## 5. Tributação e obrigações acessórias

Não pesquisado (a cota de buscas acabou). Pelo conhecimento prévio [N]:

- **O canal não muda a tributação.** A ordem vinda de software de terceiro é uma operação comum da corretora, que continua responsável por:
  - emitir a nota de corretagem;
  - reter o IRRF "dedo-duro" (0,005% em operações comuns, 1% sobre o resultado de day trade);
  - informar à Receita (DIRF/e-Financeira e sucessores);
  - fornecer o informe de rendimentos.
- **Cálculo e DARF.** O ganho de capital mensal e o DARF continuam a cargo do investidor. Day trade e operações comuns têm alíquotas separadas, e day trade com o mesmo ativo em lote padrão e fracionário conta junto.
- **Isenção de R$ 20 mil/mês.** A aplicação às **units** e a vigência em 2026 (houve propostas de mudança em 2025) são uma **pergunta em aberto**.
  - Um comentário de fórum diz que a isenção não vale para units e que teria sido extinta em 2024 [T]. Não é confiável; precisa de fonte da Receita.
- **Ponto para o terminal.** O `LEDGER` local do PersonalBB não substitui a nota de corretagem. As ordens enviadas pelo terminal devem ser **conciliadas** com as notas e execuções da corretora.

---

## 6. Proteção ao consumidor e responsabilidade por ordens erradas

**Corretora [S].**
- Responde pela execução e pelos controles de risco: limites operacionais, rejeição de ordens acima do limite, monitoramento da exposição (RCVM 35, art. 16).
- Responde pela diligência sobre plataformas de terceiros **conectadas ao seu OMS** (Ofício 6/2020).
- O DMA reduz a participação do intermediário, mas **não a sua responsabilidade**: ele pode alterar ou cancelar ordens e bloquear o acesso (relatório CVM 7178).

**Responsabilidade objetiva [T].** Um artigo do Migalhas sustenta que, em defeito do serviço (falha no home broker, execução errada, liquidação indevida), a corretora responde **independentemente de culpa**, desde que provados o nexo causal e o dano. É opinião, não norma.
- https://www.migalhas.com.br/depeso/340455/cliente-tem-direito-a-indenizacao-se-robo-de-investimento-errar

**Fundamento geral [N].**
- O **CDC** se aplica às instituições financeiras (Súmula 297 do STJ).
- O **MRP** (Mecanismo de Ressarcimento de Prejuízos) da BSM cobre prejuízos causados por ação ou omissão do participante, como execução infiel de ordem. Não cobre erro do próprio investidor nem do software do investidor. O limite por reclamação não foi verificado.

**Software do próprio usuário [N, inferência].**
- **Erro do PersonalBB:** quantidade, ticker com ou sem F, lado, preço ou ordem duplicada gerados pelo terminal e enviados com as credenciais do titular contam juridicamente como **ordem do cliente**. A corretora executa o que recebeu, e o prejuízo tende a ficar com o investidor.
- **Exceções:** a corretora pode responder se falhou num controle obrigatório (limite operacional, rejeição de ordem fora dos parâmetros) ou se a plataforma era dela ou contratada por ela.
- **Termos de uso:** os contratos de intermediação e os termos de uso do MT5, do ProfitDLL e das APIs costumam transferir ao cliente a responsabilidade pelo uso de robôs e integrações. A leitura de cada contrato fica pendente.
- **Na prática, o PersonalBB deve ter:**
  1. confirmação explícita antes de cada ordem;
  2. limites locais de quantidade e valor;
  3. proteção contra envio duplicado (idempotência);
  4. registro (log) com hora, payload e resposta da corretora;
  5. conciliação com as execuções.

  Isso acompanha o que a BSM exige das corretoras em testes e monitoramento de algoritmos de terceiros.

---

## 7. Síntese para a decisão

1. **Regulação.** Nada impede o titular de enviar as próprias ordens por software de terceiro. O caminho regulatório é o **DMA 1/2 via plataforma ou ponte da corretora**, com a corretora como intermediária responsável, aplicando o LiNe e os limites e supervisionada pela BSM.
2. **Tamanho do DMA 3/4.** Conexão direta e co-location exigem patrocínio da corretora, certificação de software na B3 (Logon FIX identificado, PQO) e custos de sessão e co-location. É desproporcional para ordens manuais de ações à vista.
3. **Algoritmos.** Não há obrigação de **marcar** ordens algorítmicas. Há obrigações da corretora de testar e monitorar plataformas de terceiros e algoritmos (Ofícios 3/2020 e 6/2020, CE 005/2021). Na prática, a corretora pode recusar ou limitar integrações não homologadas.
4. **Open Finance.** Não serve para enviar ordens: renda variável é só leitura, em D-1.
5. **Mecânica.** O roteador precisa dividir ordens entre lote padrão e fracionário (sufixo F) para ações e units. FII sempre em lote de 1, sem F. Leilão só com ordem limitada. Grade horária configurável: o after-market de ações existe em parte do ano e não existe desde 03/11/2026.

## 8. Perguntas em aberto

- Texto integral do art. 16 da RCVM 35 e do Ofício-Circular CVM/SMI 6/2020 (e se foi revisto depois da RCVM 35).
- Tipos de ordem e validades aceitos no PUMA à vista e no fracionário (stop, mercado com proteção, VAC/VAD), túneis de preço e regra de leilão do fracionário. Conferir no MPO de Negociação de 16/03/2026.
- Lote padrão oficial das units (100?) e a grade oficial do OC 050/2026-VNC, incluindo a pré-abertura e o conflito "18h45".
- Conteúdo da CE 010/2022 (origem das ordens): ela obriga a corretora a capturar IP ou dispositivo de ordens vindas de API ou ponte?
- Tributação: isenção de R$ 20 mil para units e ações em 2026; nenhuma consequência fiscal específica do canal (confirmar com a Receita).
- Limite atual do MRP da BSM e se ele cobre falha de plataforma de terceiro contratada pela corretora.
- Taxas de DMA 2/3 para pessoa física (não encontradas).
