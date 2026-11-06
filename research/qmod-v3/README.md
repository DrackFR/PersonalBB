# QMOD v3: implementação de referência da mecânica

Implementação mínima da mecânica descrita em `docs/modelo-quantamental-v3.md` (versão 3.0-rc6). Usa só a biblioteca padrão do Python (3.8 ou superior). Serve para conferir a contabilidade antes de qualquer teste de desempenho (seção 14.11) e para ser portada depois para a função QMOD do terminal.

## Rodar os testes de mecânica

```
cd research/qmod-v3
python -I tests/test_mecanica.py
```

Saída esperada: a lista de casos com `ok` e, no fim, `58/58 casos passaram`. Cada caso usa dados sintéticos com o resultado calculado à mão. O calendário é de dias úteis a partir de 2/1/2024, sem feriados, com fins de mês nos índices 21, 42, 63, 85, 108 e 128.

```
python -I tests/test_propriedades.py
```

Teste de propriedades: 360 simulações aleatórias com sementes fixas, todos os tipos de evento, suspensões, saídas da bolsa, quedas do índice e a pausa de aportes. Verifica que o razão de caixa fecha com a soma das contas, que nenhuma conta ou quantidade fica negativa e que K_lib só existe durante episódios. Saída esperada: `360 simulações, 0 com falha`.

## Módulos

| Arquivo | Seções | Conteúdo |
|---|---|---|
| `qmodv3/valuation.py` | 6.3, 7, 9.6 | Taxas nominais, WACC, valor conservador com e sem crescimento, margem de segurança, valuation reverso, bloqueio do experimento 8, estresse de sobrevivência, trava com beta |
| `qmodv3/scoring.py` | 5.1, 6.2 | Winsorização, percentis no setor, dimensões com métrica essencial e cobertura, Q com dimensões ativas, V |
| `qmodv3/selection.py` | 8 | Nota composta, lista com permanência e entradas, grupo econômico |
| `qmodv3/sim.py` | 3.1, 3.5, 3.6, 9, 10, 11, 14.8 | Simulador diário com fechamento de mês: contas, reserva e episódios, ordens por valor com conta de origem, execução com suspensão, eventos, saídas da bolsa, limites obrigatórios, IR |

## Convenções

- Taxas em fração (0,12 = 12%), nominais salvo indicação.
- `None` significa inconclusivo e nunca autoriza uma compra que dependa do cálculo.
- Compras são ordens por valor: a quantidade sai do preço de execução, e nenhuma conta fica negativa.
- O simulador recebe os sinais (lista, filtros, notas, margem de segurança) de uma estratégia externa, `strategy(dia, sim) -> dict`. A docstring de `Sim.run` lista os campos.

## Base real e camada point-in-time

As bases ficam fora do repositório (cerca de 1,4 GB) e são remontadas a partir dos arquivos brutos, um comando por base (só biblioteca padrão; os caminhos de entrada estão no topo de cada programa):

| Programa | Base | Relatório |
|---|---|---|
| `pipeline/cotahist.py` | `precos.sqlite` (COTAHIST 2008–2026) | `base/relatorio_precos.md` |
| `pipeline/cvm.py` | `fundamentos.sqlite` (DFP/ITR, parecer do auditor) | `base/relatorio_fundamentos.md` |
| `pipeline/cadastro.py` | `cadastro.sqlite` (cadastro, FCA, FRE, IPE) | `base/relatorio_cadastro.md` |
| `pipeline/macro.py` | `macro.sqlite` (CDI, IPCA, Tesouro, NEFIN, Ibovespa, IDIV) | `base/relatorio_macro.md` |
| `pipeline/eventos.py` | `eventos.sqlite` (papéis, proventos, eventos, saídas; lê `base/documentos_*.csv`) | `base/relatorio_eventos.md` |

`pipeline/pit.py` é a camada point-in-time (cada acessor só vê o que se sabia na data); `pipeline/trava.py` impede cálculo de desempenho na amostra reservada. `qmodv3/sinais.py` é a camada de sinais da v3 (J, Q, V, valuation, trava, seleção e estratégia). `pipeline/cvm_financeiro.py` monta `base/financeiro.sqlite` (resultado financeiro e juros pagos do J5). `etapa0/` porta a v2.1 para essa camada, com as chaves da decomposição dados × regras. As simulações (etapa 0 e v3) só rodam com a liberação conferida pelo registro (`trava.checa_liberacao`: especificação em vigor, rc6 ou posterior, com o SHA-256 do arquivo). As aprovações da seção 14.10 estão em `base/aprovacao_*.md`.

```
python -I tests_pit/test_pit.py
python -I tests_pit/test_futuro.py
```

## O que ainda falta

- Etapa 0 (depois da aprovação de metodologia).
- Sinais da v3 com dados point-in-time (filtro J, dimensões D1 a D5, V, valor conservador, trava) e a estratégia que alimenta `qmodv3/sim.py`.
- Desenvolvimento (seção 12), benchmarks, métricas e estatística da seção 14.
