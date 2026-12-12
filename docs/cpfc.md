# CPFC — commodity forecasts (`cpfc.py`)

UI: `CPFC` (`functions/cpfc.ts`).

## Route

`GET /api/cpfc` → `{wb{release,previous,years,forecast_years,prev_years,url,rows[{name,unit,group,kind,values,chg,prev,
last{month,value}}]}, steo{issue,forecast_from,rows[{id,unit,values,forecast[]}]}, sources, note}`.

## Sources

* World Bank Commodity Markets Outlook forecast PDF (`sources/wbcmo.py`, April and October, CC BY 4.0), read with
  `pdftext.py`; a layout change raises an error instead of guessing.
* EIA STEO (`sources/eia_outlook.py`): Brent, WTI, Henry Hub; annual means computed from twelve months.
* World Bank Pink Sheet (`sources/wbpink.py`): latest monthly price; series stopped 12 months or more are left blank.

These are institutional forecasts, not futures prices or a consensus.
