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


## Added 2026-12-12: euro, UK, inflation swaps and linker indices

Functions: **ILBE** (tabs US, BR, EU, UK, SWAPS, IDX), **SWIL** (SWAPS tab), **ILBI** (IDX tab).

* US: `swaps` = the CPI-U zero-coupon inflation swap curve from DTCC prints (swapcurves.py), and per tenor `swap` and
  `swap_basis_bp` = swap − TIPS Fisher breakeven.
* EU (`region=EU`, was "unavailable"): `swaps` (HICPxT and French CPI ex-tobacco swap curves, Δ 1D/1W/1M, 5y5y, history
  of the stored sessions, `pending`) and `real` = synthetic real rate at 2/5/10/20/30 years = ECB AAA nominal spot
  deflated by the HICPxT swap (computed). Linker yields (OATi, BTP€i, Bund€i) have no open source.
* UK (`region=UK`, new): `gilts` = Bank of England IADB zero curves at 5/10/20 years — nominal (IUDSNZC/IUDMNZC/IUDLNZC),
  real (IUDSRZC/…) and implied RPI inflation (IUDSIZC/…), Δ 1M/1Y, 5y5y, history (`years` 1–10) — and `swaps` = the RPI
  swap curve. kv `ilbe:boe:<years>` (6 h).
* `/api/ilbe/indices` (ILBI): ANBIMA IMA family from `ima_completo.txt` — `rows [{name, level, d1, mtd, ytd, m12, m24,
  duration_du, duration_years, weight, market_value, pmr, convexity, yield, redemption_yield, linker}]`, `history` of the
  IMA-B indices (one point per day the app read the file, kv `ilbe:ima:<date>`, kept). Global linker indices (Bloomberg,
  ICE, FTSE) are licensed.
