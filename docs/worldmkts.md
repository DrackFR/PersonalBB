# FICM, WB, WBIX, WEIF, EMKT, MRV, EMEQ — world bond and emerging markets screens (`worldmkts.py`)

UI (`functions/worldmkts.ts`): `WB [E|DM]` / `WB <ISO-2>` (aliases `WBX`, `WBMV`, `WBI`), `WBIX`, `WEIF`,
`EMKT [EM|DM|ALL] [REG]` (aliases `EMG`, `EMMV`), `MRV [EM|DM|ALL]`, `EMEQ [EM|<ISO-2>]`.

## Fixed income monitors

`FICM [IG|HY|EM]` compares ICE BofA index option-adjusted spreads with rating or regional
buckets. FRED percentage points are multiplied by 100 for bp. Changes use the last observation
on or before each calendar cutoff. The orange diamond marks the sample mean, the blue dot the
latest observation. LQD, HYG and EMB are separate USD price references. EMB tracks sovereign debt
and is not the EM corporate index. These are neither CDX levels nor ETF spreads.

`WB` uses generic TradingView government benchmarks at 2, 5, 10 or 30 years. Yield spreads
compare matching tenors, including for filtered views. The slope always uses 10Y minus 2Y.
The mini chart connects 1M, 1W, 1D and current yield snapshots. The range shows 52-week extremes.
Select a country for news and related markets, or a benchmark for its curve. CDS estimates
are trade-implied and the change spans available observations in the 10-day window.

## Routes

| Route | Returns |
|---|---|
| `GET /api/worldyields?set=all&tenor=10Y` | `{rows[{code,symbol,price,price_change,low,high,y,y10,d1_bp,w1_bp,m1_bp,ytd_bp,y1_bp,y2,slope_bp,vs_us_bp,vs_de_bp}]}` |
| `GET /api/worldcurve?country=` | `{country, points[{tenor,y,...}]}` |
| `GET /api/bondindices` | `{indices[ICE], etfs[], errors}` |
| `GET /api/bondindices?mode=FICM` | `{rows[{id,name,group,points[[date,bp]]}]}` |
| `GET /api/bondindices?mode=ETF` | `{rows[{symbol,last,d1_pct,low,high,...}]}` |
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
