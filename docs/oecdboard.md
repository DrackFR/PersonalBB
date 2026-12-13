# OECD — country board (`oecdboard.py`)

UI: `OECD`, `OECD <area> <id>` (`functions/macroboards.ts`).

## Routes

| Route | Returns |
|---|---|
| `GET /api/oecd` | `{rows[{area,cells{id:{v,period,chg}}}], indicators, sources, notes}` |
| `GET /api/oecd/series?area=BRA&id=cpi` | `{points[[period,value]], ...}` |

Ids: cli, bci, cci, gdp, cpi, une, r3m, y10, shares (y/y computed from the index).

## Source

OECD Data Explorer SDMX (csvfile). kv `oecdboard:*`.

## Limits

The euro area changed composition in 2026: the series that ends latest of EA20/EA21 is shown, and some indicators
(CPI) still stop at 2025-12 there. Periods differ by indicator and are shown per cell.
