# BFIX / FIXI: intraday and daily fixings of a pair

Worker `fxintraday.py`, UI `fxfix.ts`. Keyless (Yahoo bars, fixing sources of docs/fxfix.md).

| Route (public) | Returns |
|---|---|
| `GET /api/fxfix/intraday?pair=&date=` | `pair,date,interval,window_s,half_hours[{epoch,utc,london,ny,value,n}]`, `named[{id,label,utc,value,n,official{source,date,value,diff_bp}}]` |
| `GET /api/fxfix/intraday/forwards?pair=&date=&at=HHMM` | `spot,utc,rows[{tenor,days,outright,points,kind}],family,sources,asof` |
| `GET /api/fxfix/fixi?pair=&date=` | `official[{source,name,date,value,gap_bp}]`, `median`, `computed[]` |

All carry `errors`/`fixture`; computed values are marked `computed`.

Method: a fixing at T is the mean of the closes of the bars ending within 150 s of T (1-minute bars, 5-minute for
older dates). Named times: Tokyo 9:55, ECB 14:15, PTAX 13:00 Brasília, WM/R-like London 16:00, New York 10:00, 12:00
and 17:00, with daylight saving by rule. Forward fixings add `fxrates.forward_curve` points to the spot fix.

Limits: about 28 days of 1-minute and 58 days of 5-minute history; indicative price without bid/ask or volume, so not
the BFIX or WM/Refinitiv benchmark.
