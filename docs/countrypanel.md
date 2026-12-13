# COUN and EMRV — country panel and comparison (`countrypanel.py`)

UI: `COUN <country>` (alias `EIU`), `EMRV [EM|DM|ALL]` (`functions/country.ts`). `EMKT`, `EMG` and `MRV` are screens of
their own (`worldmkts.py`, docs/worldmkts.md).

## Routes

| Route | Returns |
|---|---|
| `GET /api/coun` | `{countries[{code,iso3,name_pt,name_en,ccy,em}]}` |
| `GET /api/coun/<country>` | rate, CPI, real rate, FX, index, ratings, premium, reserves, FDI, `macro{years,forecast_from,rows}`, `governance{year,rows}`, sources |
| `GET /api/emrv?set=em\|dm\|all` | `{year, rows[], sources, failed{index,reserves}}` |

## Sources

IMF WEO (`sources/imfweo.py`), BIS rates/CPI/FX (`macrofetch.py`), Yahoo index history, sovereign ratings (Wikipedia,
`sources/sovereign_ratings.py`), World Bank (reserves in months of imports, net FDI; Worldwide Governance Indicators,
estimates from -2.5 to 2.5), Damodaran premiums (`eqrp.py`).
Registry of countries: `countryref.py`.

## Limits

* FX change is positive when the currency strengthens against the US dollar.
* A country without BIS policy rate (for example TW, SG) or without a World Bank series shows blanks.
* The first call is slow (many countries, several sources); results are cached.
