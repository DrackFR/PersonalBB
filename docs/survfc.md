# SURV — forecasts side by side (`survfc.py`)

UI: `SURV [US|XM|BR]` (`functions/survfc.ts`).

## Route

`GET /api/surv` → `{years[4], long_run: "LT", areas[{code, variables[{id, rows[{source,def_pt,def_en,round,values{year|LT},
computed[]}]}]}], sources}`. Variables: gdp, inflation, core, unemployment, rate, fx.

## Sources

US: Philadelphia Fed SPF (median) and FOMC SEP (median). Euro area: ECB SPF (mean) and ECB staff projections.
Brazil: BCB Focus (median). All: IMF WEO as a reference (a projection, not a survey).

## Limits

* Definitions differ (Q4/Q4, annual average, year end); each line says which.
* US SPF real GDP growth is computed from forecast levels, so it starts next year.
* No free survey for other countries is included.
