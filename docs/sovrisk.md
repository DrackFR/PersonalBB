# WCDM, SRSK — sovereign CDS and sovereign risk (`sovrisk.py`)

UI: `WCDM [E]`, `WCDM <ISO-2>`, `SRSK [ALL|EM|DM]` (alias `CSDR`) (`functions/sovrisk.ts`).

## Routes

| Route | Returns |
|---|---|
| `GET /api/sovcds?days=10` | `{rows[{code,name,spread_bp,date,chg_bp,trades,notional,capped,pd5,recovery,prior,rating}], from, to, unmatched}` |
| `GET /api/sovcds/history?country=BR&days=60` | `{series[{day,spread_bp,trades,notional}], trades[], prior, recovery}` |
| `GET /api/sovrisk?set=all\|em\|dm` | `{rows[{spread_bp,basis,bond_vs_us_bp,rating,default_spread_bp,pd5,pd5_rating,debt_gdp,fiscal_balance,current_account,inflation,score}], year}` |

## Sources and method

* Trades: DTCC swap data repository public daily files (SEC and CFTC reporting), `sources/sdr_sovcds.py`; new trades only.
* Spread of a trade (computed): the reported spread, else the price, else the upfront solved for a flat hazard rate
  (recovery 40% developed, 25% emerging, discount rate as in the module); the upfront direction is not reported, so
  the solution nearer the prior (Damodaran CDS, the rating's default spread or the bond spread) is taken.
* Daily spread: median of the 5-year trades (4 to 6 years). PD = 1 − exp(−s/(1−R)·5).
* SRSK spread basis: DTCC, else Damodaran's yearly CDS snapshot, else the 10-year spread vs the US (`basis`).
* Debt, fiscal balance, current account and inflation: IMF WEO; score 0-100 = mean rank of the measures (needs three).

## Limits

US-reported trades only, so thin names may have none. Index trades (CDX.EM) are not a country. Capped notionals are
lower bounds. The computed spread is an estimate, not a dealer quote.
