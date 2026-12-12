# Intraday chart variants, intraday spreads, volume at time and chart education

The mnemonics follow the public Bloomberg charting guide kept by the Yale library (the source of the coverage rows).

## Intraday shortcuts (`intradaypresets.ts`)

Each runs `<security> CHART …`; the bar, range, style or study you type replaces the default.

| Command | Guide's description | Runs |
|---|---|---|
| `IGOC` | intraday prices graph (the I- variant of `GOC`, Ichimoku cloud) | 5MIN 5D candles + `ICHI` |
| `IGPF` | prices and Fibonacci lines | 15MIN 5D candles + `FIBPIV` |
| `IPTS` | intraday parabolic systems | 5MIN 5D candles + `PSAR` |
| `ITAS` | intraday stochastic systems | 5MIN 5D candles + `STOCH` |
| `PTPS` | stop-and-reversal (SAR) points | DAILY 6M candles + `PSAR` |
| `WLPR` | Williams %R graph | DAILY 6M candles + `WILLR` |
| `KAOS` | Hurst exponent | `SDIAG <security>` (daily returns) |

A range the intraday chart does not draw (1Y…) turns an intraday shortcut into daily bars. `FIBPIV` draws the previous
period's Fibonacci levels; a retracement between two chosen points is the chart's Annotate tool.

## Intraday spreads (`hsxi.py`, `hsxi.ts`)

`HSE A B` (price, difference and ratio; 5MIN 5D), `SGIP A B` (hedge ratio, bands, z, half-life, Engle–Granger; 5MIN 5D),
`ISGP A B` (30 days on 30MIN bars). Each can switch between `PRICE`, `NORM`, `PCT` and `STAT`; the math is `hsx.py`'s.

`GET /api/hsxi/<a>/<b>?mode=price|norm|pct|stat&interval=1m…90m&range=1d|5d|1mo|3mo&window=60&hedge=ols|tls`

- Bars are those of the CHART intraday path (`intraday.bars`), joined on the bar start floored to the bar size.
- Prices are as traded (no dividend adjustment); the window includes the overnight gaps, so returns, correlation and the
  ADF see them. β is in sample.
- Different exchanges only match where their sessions overlap.

## Volume at time and volume bars (`volat.py`, `volat.ts`)

`<security> VAT [bar] [<n>D]` and `<security> VBAR [bar] [1D|5D|1M|3M]`;
`GET /api/volat/<sec>?view=vat|vbar&interval=…&days=20&range=5d`.

- A session is a day on the exchange clock: B3 (UTC−3), US (New York, with DST), everything else UTC.
- VAT averages the previous `days` sessions at each time of day. A session counts at a time only when it traded before
  and after it (0 if it had no bar there). RVOL = today's cumulative ÷ average cumulative to the same time; projected
  day = average session × RVOL.
- The source limits the history: Yahoo keeps 1-minute bars 7 days and bars under 1 hour 60 days; Tiingo's US volume is
  IEX only. When the wide range is refused a narrower one is used, and the screen says how many sessions went in.
- A security without volume (index, FX) is refused.

In fixtures mode `hsxi` and `volat` answer only for `DEMO3`, `DEMO4` and `DEMO.US` (synthetic, labelled FIXTURE).

## Chart education (`gedu.ts`, `gedu-core.ts`, `studydefaults.ts`)

`GEDU [study]` explains every study of `studyregistry.ts` (what it measures, how to read it) over a mini chart of the
security, or of a labelled synthetic series. `TDEF [study]` shows the definition followed, ALGO's difference, parameters
and outputs, and saves your own default parameters (browser storage). No model calls.

The saved defaults reach a chart as `P:<study>;…` tails, written by `GEDU`, `TDEF` and the intraday shortcuts; `CHART`
typed directly still uses the factory values until `studies.ts paramsOf` reads them too.

A new study needs an entry in `GUIDES` (`apps/desktop/tests/intraday-charts.test.ts` checks it).

## Not covered

- **Time and sales:** `TAS` already shows Hyperliquid perpetuals and, with MetaTrader 5 open, B3 trades. No source the
  worker has gives a US trade tape.
- **`TAS` in the guide** (historical stochastics) keeps its current meaning here; use `ITAS` or `CHART STOCH`.
- **`BOOK`:** in the guide it is Bloomberg Press books; here it stays the alias of `DOM` (depth).

## Tests

```
python -m pytest sidecar/tests/test_hsxi.py sidecar/tests/test_volat.py
cd apps/desktop && node --experimental-strip-types --no-warnings --import ./tests/resolve-ts.mjs tests/intraday-charts.test.ts
```
