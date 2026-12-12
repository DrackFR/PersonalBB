# FXFIX / BDXY / XNDF: central-bank fixings, dollar index, traded NDF and basis

Worker `fxfix.py`, source `sources/cbank_fixings.py` (BoC, Norges, Riksbank, NBP, BoE, Fed H.10 via FRED) plus BCB PTAX,
ECB and `fxrates.py` (DTCC). UI `fxfix.ts`. All keyless.
Commands: `FXFIX [BRL] | FXFIX USDBRL [90D] | FXFIX INDEX [BROAD|G6|EQUAL] [5Y] | FXFIX NDF` (aliases `BFIX`, `FIXI`,
`OTC`); `BDXY` opens the index; `XNDF` (alias `XCCY`) opens NDF and basis.

## Routes (all public)

| Route | Returns |
|---|---|
| `GET /api/fxfix?quote=USD\|BRL` | `sources[{id,name,base,time,page}]`, `rows[{pair,date,median,n,range_bp,cells{src:{date,value,gap_bp}}}]` |
| `GET /api/fxfix/pair?pair=&days=7-365` | `pair`, `sources`, `rows[{date,median,values}]`, `summary[{source,n,mean_bp,mean_abs_bp,max_abs_bp,last,last_date}]`, `notes` |
| `GET /api/fxfix/index?basket=BROAD\|G6\|EQUAL&years=1-20` | `value`, `date`, `coverage`, `series`, `weights`, `changes{1w,1m,3m,1y,ytd}`, `fed` (DTWEXBGS comparison) |
| `GET /api/fxfix/ndf` | `ndf[{pair,date,rows[{label,date,points,mid,lo,hi,n,usd}]}]`, `basis[{ccy,points[{years,bp,trades,session}]}]`, `note` |

All carry `errors` and `fixture`.

## Method

Cross rate = price of base / price of quote in the publisher's currency. Median and gap (bp) only among values of the
same date. Index: chain-linked weighted log returns of ECB rates, base 100; BROAD uses the Federal Reserve's broad-dollar
weights (coverage below 100%: the ECB does not quote ARS, CLP, COP, RUB, TWD, VND; SAR held at 3.75); G6 is the ICE DXY
formula on ECB rates; EQUAL is nine G10 currencies.

## Limits

- Fixings are struck at different hours: a gap is mostly market movement. BoE lags a day, the Fed series about a week;
  Riksbank gives only the latest day.
- Not Bloomberg BFIX or BBDXY, and not ICE's DXY print.
- NDF and basis are DTCC-reported trades, not quotes. No free source for EFP.
- RBA refuses scripts, CNB timed out, SNB publishes monthly averages only, Banxico needs a token: none is used.
