# Swap, OIS and inflation-swap curves, swaption vols: `swapcurves.py`

Functions: **WS** (alias IRSB; tabs MATRIX, CURVE, HIST, INFL), **OIS** (CURVES, PATH), **NSV** (ATM, CUBE, PRINTS),
**VCUB** (CUBE). Source: the public DTCC swap data repository (`sources/dtcc_sdr.py`, CFTC part 43 cumulative
end-of-day RATES file, ~1.5 MB per session, keyless). Method and filters: the module docstring.

## Routes (GET, public data)

| Route | Query | Result |
| --- | --- | --- |
| `/api/swpc` | `kind` all\|ois\|ibor, `ccy` (comma list), `date` | `tenors`, `rows [{id, currency, name, kind, rates[], n[], chg {1D,1W,1M: bp[]}}]`, `compare_dates`, source meta, `method` |
| `/api/swpc/curve` | `id`, `date` | one curve: `tenors` (per tenor: rate, median, wmean, low, high, n, notional), `curve` rows (years, df, zero, fwd3m, fwd1y, par, dv01_per_mm), computed `forward_par`, traded `forward_traded`, `fixed_leg` |
| `/api/swpc/history` | `id`, `tenor` (comma list), `sessions` ≤ 260 | `series {tenor: [{date, value}]}`, `pending` (sessions not downloaded yet; at most 4 per call) |
| `/api/swpc/inflation` | `date` | zero-coupon inflation swap curves (USD CPI-U, EUR HICPxT, EUR French CPI, GBP RPI) with Δ and 5y5y |
| `/api/swpc/vol` | `ccy` | ATM normal-vol grid expiry × tenor, cube by strike offset (−200…+200 bp), the swaption prints, MOVE (Yahoo `^MOVE`), realised normal vol of the Treasury 2/10/30Y |
| `/api/swpc/policy` | — | per OIS curve: overnight fixing (rfr.py) and the implied path of 3-month forwards vs that fixing (`steps [{end, fwd3m, vs_on_bp}]`) |

kv: `swpc:day:<date>` (compact, kept), `swpc:full:<date>` (latest 12 sessions), `swpc:miss:<date>`. Fixtures mode:
synthetic sessions.

## Checked live (2026-12-11 file)

25,562 rows. USD SOFR 10Y ≈ 4.50, EUR €STR 10Y ≈ 2.96, EURIBOR 10Y ≈ 3.21, SONIA 10Y ≈ 4.59; 325 swaption vols
(USD ATM 1y10y ≈ 97 bp/yr; EUR 70–90). The matrix answers in ≈ 5 s on a cold cache (one download), then from kv.

## Limits

Prints are trades, not dealer quotes: a tenor without a trade that day is blank (never 0). IBOR curves are
single-curve with an annual fixed leg (approximation). Swaption vols are estimates from public premiums on a curve from
the same prints, shown in italics with their count; capped notionals and premiums in another currency are skipped. US
persons' trades only (CFTC scope): non-USD curves are the subset reported to DTCC. History grows with the sessions
downloaded (at most 4 missing ones per call).
