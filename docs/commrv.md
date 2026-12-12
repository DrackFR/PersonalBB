# CRVP: commodity relative value

Worker `commrv.py`; UI `crvp.ts`. Command: `CRVP [id]`.

## Route (public)

`GET /api/crvp` returns `{items, errors, fixture}`. Item: `{id, group, pt, en, unit, inputs, formula_pt, formula_en,
freq, date, value, pct, z, mean, pct5, z5, mean5, min, max, n, first, series, source, url}`.

Ids: `soy_crush`, `oil_share`, `soy_corn`, `wheat_corn`, `hrw_srw`, `cattle_corn`, `hog_corn`, `gold_silver`,
`copper_gold`, `brent_wti`, `arabica_robusta`, `urea_maize`, `dap_soy`, `pump_parity`, `mill_parity`. `mill_parity` also
has `equivalent_usc_lb`, `sugar_usc_lb`, `ethanol_brl_m3`, `usdbrl` and no series.

## Method

Yahoo continuous futures (weekly closes, 10 years), World Bank Pink Sheet (monthly since 2000), ANP pump prices (weekly,
3 years); mill parity from the B3 hydrous ethanol future, PTAX and ICE sugar. Formulas are in the module docstring and in
each item. Percentile = share of history at or below the latest value; z = (latest - mean) / standard deviation; both on
all history and on 5 years; blank under 20 observations.

## Limits

- Continuous futures are not adjusted at rolls.
- Mill parity needs the brapi token for the B3 ethanol future (without it: listed in `errors`) and ignores taxes,
  freight and fixed costs.
- Positioning is the existing CFTC function.
