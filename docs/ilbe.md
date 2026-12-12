# Inflation breakevens: `ilbe.py`

Function: **ILBE** (aliases ILBI, SWIL).

## Routes (GET, public data)

| Query | Result |
| --- | --- |
| `region=US&years=1..10` | `date, rows [{years, nominal, real, bei, bei_fisher, d1M, d1Y}]` (%, bp), `fwd5y5y`, `history {"5","10","30": [{date, value}]}`, `note`, `source` (Treasury par nominal + real yield curve CSVs), `fixture` |
| `region=BR&step=W\|M&points=2..104` (default 26 weekly / 12 monthly) | `swaps {date, rows [{tenor, tenor_en, dc, du, pre, real, bei, interp}], history {dc: [{date, value(bei), pre, real}]}, pending}` (B3 DI × pré and DI × IPCA swap file); `titles {date, swap_date, rows [{symbol, name, kind, maturity, dc, du, real, pre, bei, macaulay, modified}]}` (Tesouro IPCA+ from Tesouro Transparente vs the pré swap at the same calendar days); `errors`, `note` |
| `region=EU` | `available: false`, `note` (no free euro real curve) |

kv: `swap:b3:YYYYMMDD` / `…:miss` (the existing swaps cache; past files never change). One request downloads at most
8 missing session files (`BACKFILL`); `pending` says how many history points are still missing and the UI asks to
reopen.

## Method

`bei` = nominal − real; `bei_fisher` = (1 + n)/(1 + r) − 1 (shown for BR as the main figure). 5y5y forward breakeven
= ((1 + b10)^10 / (1 + b5)^5)^(1/5) − 1 on the Fisher breakevens (approximation from par, not zero, curves).
Tesouro IPCA+ durations from `bonds.price` (DU/252).

## Limits

Short BR tenors (≤ 6M) of DI × IPCA reflect IPCA already accrued in the month (seasonality), not expectations. US
breakevens from par curves, not zero curves; no inflation-risk-premium adjustment. Euro area / UK linkers: no free
real curve (ECB publishes nominal only; BoE real curves are monthly files, not wired).
