# CBRT — central banks (`cbpanel.py`)

UI: `CBRT [BANK]`, shortcuts `ECB`, `BOJ`, `PBOC`, `SNB`, `CBR`, `RBI` (`functions/cbrt.ts`).

## Routes

| Route | Returns |
|---|---|
| `GET /api/cbrt` | `{as_of, banks[], sources{rates,cpi,assets}, targets_as_of, notes[], fixture}` |
| `GET /api/cbrt/<bank>` | `{bank, history[[date,rate]], cpi_series, assets_series, reserves[{month,fx_usd_bn,gold_usd_bn}], meetings, releases[{title,url,date}], sources, ...}` |

`<bank>`: FED, ECB, BOE, BOJ, BOC, SNB, RBA, PBOC, CBR, RBI, BCB (aliases such as US, BCE, COPOM, RBOI).

Bank row: `rate, rate_date, last_move{date,from,to,bp}, chg_12m_bp, cpi, cpi_month, target{mid,low,high,measure,as_of},
gap_pp, real_rate, assets{value_bn,month,ccy,yoy_pct,usd_bn}, next_meeting, next_approx, last_meeting, pending_decision`.

## Sources and method

* Policy rate, CPI and total assets: BIS statistics (`macrofetch.py`; WS_CBPOL, WS_LONG_CPI, WS_CBTA), keyless.
* Real rate (computed): `(1 + rate) / (1 + CPI y/y) - 1`, ex post.
* Inflation targets: static table in `countryref.py`, checked 2026-12-12.
* Reserves: IMF International Liquidity (`sources/fxsurveys.py`).
* Meetings: Fed calendar and BCB calendar live; ECB, BoE, BoJ, BoC, SNB, RBA, CBR, RBI from published 2026/2027
  schedules (static `SCHEDULE`, checked 2026-12-12, each with its page); PBoC LPR date, approximate.
* Releases: each bank's press feed (`sources/cbfeeds.py`); PBoC has none.

## Limits

* The BIS series can trail a decision by days; `pending_decision` flags a meeting newer than the last observation.
* `SCHEDULE` must be extended each year; when it runs out, `meetings.exhausted` is true.
* The Bank of Russia feed is in Russian. Several feeds keep only recent items, so a bank can show no release.
* BIS has no total assets for Russia (blank).
