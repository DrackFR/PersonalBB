# Backtest de pesquisa do modelo quantamental v2.1

Código usado para gerar `docs/qmod-backtest-v2.1.pdf`. É código de **pesquisa** (pandas, numpy, matplotlib), separado do sidecar, que só usa biblioteca padrão. A função QMOD do terminal deve reimplementar a lógica em stdlib.

## Entrada

- `personalbb.sqlite` (cópia do banco em `%LOCALAPPDATA%\PersonalBB\state\`): `price_bar` (brapi), `kv` (`brapi:<TICKER>:max:v3` com proventos e eventos), `pit_shares`, `macro_obs` (CDI SGS 12, IPCA SIDRA 1737), `security`.
- `dfp_cia_aberta_2013.zip` … `dfp_cia_aberta_2026.zip` e `cad_cia_aberta.csv` (cache da CVM em `%LOCALAPPDATA%\PersonalBB\data\raw\cvm\`).

Os caminhos estão fixos em `/home/claude/bt/...` nos scripts. Ajuste para a sua máquina antes de rodar.

## Ordem de execução

1. `build_fund.py <pasta_cvm> <saida/fund.csv>`: fundamentos anuais point-in-time dos DFPs.
2. `run.py`: revisões anuais (9 checks automatizáveis), painel de métricas e Valuation Score. Gera `cache.pkl` e `reviews.csv`.
3. `sims.py`: simula v2.1, as variantes e os benchmarks com aportes mensais. Gera `sims.pkl`.
4. `analysis.py`: métricas (TWR, Sharpe, queda máxima, TIR, excesso).
5. `extra.py`: evidência por critério, tercis de V, retornos anuais, giro.
6. `charts.py` e `report.py` (+ `report_template.md`): figuras e relatório (pandoc + xelatex).

`qv2.py` é a implementação de referência do Apêndice A do documento (`water_fill`, aporte).

## Problemas de dados tratados

Veja a seção "Correções de dados aplicadas" do PDF: volume do brapi na base de ações da época, quatro eventos que o brapi não ajustou, a restituição de capital da Bradespar, um preço zero e o choque real de 26/10/2026.

## Limitação principal

O universo tem só as ações com preço no banco, todas listadas hoje (viés de sobrevivência). Para um teste sem viés, importe o COTAHIST da B3 pela função `IMPORT` e use o universo point-in-time (`pit_listing`), como a função FCTR faz.
