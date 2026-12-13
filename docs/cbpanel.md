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
* Releases: each bank's press feed (`sources/cbfeeds.py`). Russia: the English key-rate statement
  (`cbr.ru/eng/press/keypr/`) before the Russian feed. PBoC (no feed): the links of its English home page.
* Latest announced decision (`announced`): FXStreet calendar (rate events per bank, `DECISIONS`), shown when it is newer
  than the BIS series. The PBoC LPR dates come from the same calendar (the approximate date is the fallback).
* Bank of Russia total assets: BIS has none; a proxy from the Bank of Russia's central bank survey (net foreign assets +
  claims on other depository corporations + net claims on general government + claims on other sectors), marked
  `proxy`, with the monetary base as a second series (`sources/cbr_survey.py`).

## Limits

* The BIS series can trail a decision by days; `pending_decision` flags a meeting newer than the last observation.
* `SCHEDULE` must be extended each year; when it runs out, `meetings.exhausted` is true.
* Several feeds keep only recent items, so a bank can show no release.
* The Russian assets figure is a survey-based proxy, not the bank's balance sheet.
