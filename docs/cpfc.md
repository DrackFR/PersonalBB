# CPFC — commodity forecasts (`cpfc.py`)

UI: `CPFC [CONSENSO]`, `CPF` (the consensus view) (`functions/cpfc.ts`).

## Route

`GET /api/cpfc` → `{wb{release,previous,years,forecast_years,prev_years,url,rows[{name,unit,group,kind,values,chg,prev,
last{month,value}}]}, steo{issue,forecast_from,rows[{id,unit,values,forecast[]}]}, sources, note}`.

## Sources

* World Bank Commodity Markets Outlook forecast PDF (`sources/wbcmo.py`, April and October, CC BY 4.0), read with
  `pdftext.py`; a layout change raises an error instead of guessing.
* EIA STEO (`sources/eia_outlook.py`): Brent, WTI, Henry Hub; annual means computed from twelve months.
* World Bank Pink Sheet (`sources/wbpink.py`): latest monthly price; series stopped 12 months or more are left blank.

These are institutional forecasts, not futures prices.

## Consensus

`GET /api/cpfc/consensus` → `{years[3], rows[{id,name_pt,name_en,unit,root,years:{y:{wb,steo,spf{period,n,mean,median,
low,high}|null,dallas,futures{avg,months}|null,consensus{mean,n,low,high}|null}}}], spf, dallas, errors, sources}`.

* `consensus` = simple mean of what exists among the World Bank, the EIA STEO annual mean and the median of the ECB
  Survey of Professional Forecasters' oil assumption (Brent only). Paid bank consensus is not included.
* `dallas` is the Dallas Fed Energy Survey's year-end expectation (WTI, Henry Hub), shown apart.
* `futures` = mean of the listed contract months of the year with a fresh price (`commcurve.curve`), converted to the
  World Bank's unit (TTF from EUR/MWh at the latest EUR/USD).
