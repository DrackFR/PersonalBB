# WB, WBIX, WEIF, EMKT, MRV, EMEQ — world bond and emerging markets screens (`worldmkts.py`)

UI (`functions/worldmkts.ts`): `WB [E|DM]` / `WB <ISO-2>` (aliases `WBX`, `WBMV`, `WBI`), `WBIX`, `WEIF`,
`EMKT [EM|DM|ALL] [REG]` (aliases `EMG`, `EMMV`), `MRV [EM|DM|ALL]`, `EMEQ [EM|<ISO-2>]`.

## Routes

| Route | Returns |
|---|---|
| `GET /api/worldyields?set=` | `{rows[{code,y,d1_bp,w1_bp,m1_bp,ytd_bp,y1_bp,y2,slope_bp,vs_us_bp,vs_de_bp}]}` |
| `GET /api/worldcurve?country=` | `{country, points[{tenor,y,...}]}` |
| `GET /api/bondindices` | `{indices[ICE], etfs[], errors}` |
| `GET /api/indexfutures` | `{rows[{symbol,exchange,country,name,last,d1_pct,...}], spot}` |
| `GET /api/emmonitor?set=` | `{rows[{code,region,index,equity,fx,y10}], regions[{region,n,equity,fx,y10}]}` |
| `GET /api/emvalue?set=` | `{rows[{real_yield,carry_bp,reer_z,crp,equity_y1,score,score_inputs}], errors}` |
| `GET /api/emstocks?country=` | `{country, countries, rows[]}` |

## Sources

TradingView scanner (yields `TVC:<CC>10Y`, indices, FX, futures, ETFs, stocks; unofficial, delayed, personal use),
Yahoo (indices the screener lacks), FRED (ICE BofA total return and OAS), BIS (CPI, policy rate, REER), Damodaran
(country risk premium). kv `wmk:*`.

## Limits

Basis-point changes are computed from the percentage change of the yield level. Regional figures are plain medians, not
index weights. Futures are continuous front contracts. Countries without a quote are left out.
