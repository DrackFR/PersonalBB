# EQRP — equity risk premiums (`eqrp.py`)

UI: `EQRP` (`functions/eqrp.ts`).

## Route

`GET /api/eqrp` → `{implied[{year,earnings_yield,dividend_yield,sp500,tbond,erp}], summary{year,erp,since,mean,percentile},
mature_erp, us_erp, countries[{country,iso2,region,rating,erp,crp,default_spread,cds}], sources, note}` (percent).

## Source

Aswath Damodaran, NYU Stern (`sources/damodaran_erp.py`): ctryprem.xlsx and histimpl.html. Updated once or twice a
year: estimates, not quotes. Mean and percentile of the implied premium are computed here.
