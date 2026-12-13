# FXFIX / FIXI / BDXY: central-bank fixings and dollar index

Worker `fxfix.py`, source `sources/cbank_fixings.py` plus BCB PTAX and ECB. UI `fxfix.ts`. All keyless.
Commands: `FXFIX [BRL|EM] | FXFIX USDBRL [90D] | FXFIX INDEX [BBG|BROAD|G6|EQUAL] [5Y]`; `FIXI [EURUSD] [date]`
(docs/fxintraday.md); `BFIX` (same doc); `BDXY` opens the index. NDF and basis moved to `XNDF` / `XCCY`.

Sources: BoC, Norges Bank, Riksbank, NBP, BoE, Fed H.10 (FRED), ECB, PTAX, and for emerging currencies CFETS (CNY),
TCMB (TRY), Bank of Israel (ILS), CNB (CZK), BNR (RON), BNM (MYR), BCRA (ARS), TRM (COP, datos.gov.co),
dólar observado (CLP, mindicador.cl) and BCRP (PEN, interbank series PD04638PD). CFETS is read 30 rows a page (larger pages answer 403); TCMB and CNB publish
one file a day, so at most 10 days are read.

## Routes (all public)

| Route | Returns |
|---|---|
| `GET /api/fxfix?quote=USD\|BRL\|EM` | `sources[{id,name,base,time,page}]`, `rows[{pair,date,median,n,range_bp,cells{src:{date,value,gap_bp}}}]` |
| `GET /api/fxfix/pair?pair=&days=7-365` | `pair`, `sources`, `rows[{date,median,values}]`, `summary[{source,n,mean_bp,mean_abs_bp,max_abs_bp,last,last_date}]`, `notes` |
| `GET /api/fxfix/index?basket=BBG\|BROAD\|G6\|EQUAL&years=1-20` | `value`, `date`, `coverage`, `series`, `weights`, `changes{1w,1m,3m,1y,ytd}`, `fed` (DTWEXBGS comparison), `market` (ICE DXY for BBG and G6, else null) |
| `GET /api/fxfix/ndf` | `ndf[{pair,date,rows[{label,date,points,mid,lo,hi,n,usd}]}]`, `basis[{ccy,points[{years,bp,trades,session}]}]`, `note` |

All carry `errors` and `fixture`.

## Method

Cross rate = price of base / price of quote in the publisher's currency. Median and gap (bp) only among values of the
same date. Index: chain-linked weighted log returns of ECB rates, base 100; BROAD uses the Federal Reserve's broad-dollar
weights (coverage below 100%: the ECB does not quote ARS, CLP, COP, RUB, TWD, VND; SAR held at 3.75); G6 is the ICE DXY
formula on ECB rates; EQUAL is nine G10 currencies.

BBG approximates the Bloomberg Dollar Spot Index: the published 2025 and 2026 BBDXY target weights (12 currencies,
effective 1 July of each year, the earliest set applied before it), chain-linked on Yahoo daily closes. It is not
Bloomberg's index: different price source and fixing time, and no intra-year weight drift.

## Limits

- Fixings are struck at different hours: a gap is mostly market movement. BoE lags a day, the Fed series about a week;
  Riksbank gives only the latest day.
- Not Bloomberg BFIX or BBDXY; the DXY comparison is Yahoo's copy of ICE's index.
- `/api/fxfix/ndf` stays for compatibility; the screens use `fxndf.py` and `fxbasis.py`.
- RBA refuses scripts, SNB publishes monthly averages only, Banxico needs a token: none is used.
