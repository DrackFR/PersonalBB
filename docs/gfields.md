# Chart functions: GFLD, MGR, GR, GRET, IRR, SKEW, VCMP, MCCL

Bloomberg chart functions PersonalBB had only in part. None of them adds a source: each composes data the worker
already reads. A value that cannot be computed is null and shows as "—"; nothing is interpolated outside the data,
extrapolated or estimated.

| Bloomberg | Command | Worker |
| --- | --- | --- |
| GE (one field with bands) | `<TICKER> GFLD` | `gfields.py` |
| MGR, RG (several fields) | `<TICKER> MGR` (alias `RG`) | `gfields.py` |
| GR (ratio and spread) | `<TICKER> GR` | `gfields.py` |
| GRET (returns compared) | `<TICKER> GRET` | `gfields.py` |
| IRR (return ranking) | `IRR` | `irr.py` |
| SKEW | `<TICKER> SKEW` | `volskew.py` |
| VCMP | `<TICKER> VCMP` | `volskew.py` |
| MCCL | `MCCL` | `breadth.py` (`/api/breadth`, unchanged) |

GE is General Electric's ticker and the command line reads a function name before a security, so a function or alias
named `GE` would capture `GE`, `GE US` and `GE US DES`. The screen is therefore `GFLD`.

## Fields (GFLD, MGR, GR, GRET)

`GET /api/gfields` lists them. `price` and the multiples are daily; the rest are per period (`freq` = Q, A or TTM).

| Field | Source | Definition |
| --- | --- | --- |
| `price` | `totalreturn.record` | close restated to today's share units: close / product of the later split factors |
| `pe`, `pb`, `ps`, `evebitda` | `pebd.py` | as PEBD: a statement counts from the day it was filed |
| `dy` | `totalreturn.record` dividends | gross cash gone ex in the 365 days up to the date, per share of that date, / that date's price. Null until the history is a year long; 0 when nothing was paid |
| everything else | `mgf.py` | MGF's fundamentals (CVM DFP/ITR, SEC XBRL) |

The window is `years` (1–15, default 5) back from the field's last observation.

**Bands.** Over the window's non-null values: mean, sample standard deviation s (n − 1), and the levels mean ± 1s,
mean ± 2s (`pebd.stats`). Percentile = share of values ≤ the current one × 100. z = (current − mean) / s. The current
value is the latest observation's: if it is null (negative earnings, say) there is no percentile or z.

## GR

`GET /api/gfields/<ticker>/pair?field=&other=&field2=&years=&freq=`

- ratio = a / b, only where b > 0.
- spread = a − b, only when both are in the same unit and, for money, the same currency.
- Alignment: two periodic series meet on the calendar quarter or year of the period (so different fiscal calendars
  compare); two daily series on the dates both have; a periodic one against a daily one is carried onto the daily
  dates from its filing date (period end + 90 days when there is none), a restated older period never replacing a
  newer one, and dropped after 550 days (`pebd.MAX_PERIOD_AGE_DAYS`).
- The ratio and the spread get the same bands as a field.

## GRET

`GET /api/gret?items=TICKER:field,…` (at most 8).

- Common start = the latest of the items' first dates with a value.
- `price` is the total return, dividends reinvested on the ex date (`totalreturn.chain`, TRA's convention).
- change = (v − v0) / |v0|, v0 = the item's first value from the start; no change when v0 = 0.
- A percentage field (margin, ROE, yield) changes in percentage points: v − v0.

## IRR

`IRR [^BVSP|^GSPC|^NDX|US|UK…|@<W list>] [1D|1W|1M|YTD|1Y] [TR]` — `GET /api/irr`.

- Index members and whole markets: one TradingView scanner call (columns `change`, `Perf.W`, `Perf.1M`, `Perf.YTD`,
  `Perf.Y`). These are **price** returns. `TR` adds the total return of up to 20 names on each side; the ranking
  stays by price.
- A W list (or `tickers=`): **total** and price returns from each security's history (first 60 names), measured back
  from its last close. 1D = last two sessions; 1W/1M/1Y start at the last close on or before 7/31/365 days earlier;
  YTD at the last close of the previous year. A history too short for the period leaves "—".
- The sector table (count, median, mean, names up) is of the whole universe; the sector filter narrows the ranking.
  A W list has no sectors.
- Fixtures mode ranks DEMO3.

## SKEW

`GET /api/skew/<ticker>?n=6` (2–10 expiries).

- IV(m) = implied volatility at strike/spot = m, linear between quoted strikes, null outside them.
- skew 90-110 = IV(0.9) − IV(1.1). Positive: downside protection dearer.
- RR 25Δ = IV(25Δ call) − IV(25Δ put) (IVS's sign). BF 25Δ = (IV(25Δ call) + IV(25Δ put)) / 2 − ATM.
- B3 and BTC/ETH: the IVS surface (`volsurface.surface`), days in DU/252. US: the OPTUS chain (monthlies when there
  are two or more), published IVs and deltas, calendar days. Expiries closer than 5 days are left out.
- History (B3 only): from the chains this app has already opened (`brapi_opt_capture`), per session the nearest expiry
  with at least 5 business days, out-of-the-money side only. Nothing is backfilled; US history is not stored.

## VCMP

`<TICKER|INDEX> VCMP [1Y|2Y|5Y|10Y|MAX] [RV63] [VS <x>]` — `GET /api/vcmp/<x>?period=&rv=&vs=`.

- IV: Cboe volatility indices and the securities they cover, or HIVG's B3 at-the-money snapshots (`ivhist`).
- RV: standard deviation of daily log returns over `rv` sessions (21 or 63 on screen) × √252.
- spread = IV − RV of the same day; mean ± 1s / 2s, z and percentile as above; ratio = IV / RV today.
- Reading a B3 name here does not add it to HIVG's daily-snapshot list. Without stored IV only realised vol shows.
- The premium against the volatility realised *afterwards* is HIVG's, not this screen's.

## MCCL

`MCCL [IBOV|IBRA|SMLL|…] [6M|1Y|2Y|3Y]`, BRDTH's data.

- RANA = (advancers − decliners) / (advancers + decliners) × 1000.
- Oscillator = EMA19(RANA) − EMA39(RANA). Summation index = running sum of the oscillator from the first computed day.
- Panes: Ibovespa, oscillator (lines at 0 and ±100), summation index.
- B3 universes only, with the index's current portfolio (survivorship bias in the past).
