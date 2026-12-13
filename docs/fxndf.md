# XNDF: NDF curves from reported trades

Worker `fxndf.py`, UI `fxderiv.ts`. Keyless (DTCC SDR).

| Route (public) | Returns |
|---|---|
| `GET /api/fxndf?date=` | `tenors`, `rows[{ccy,session,prev_session,spot,tenors{t:{points,outright,yield,change}},trades,usd,fixing}]` |
| `GET /api/fxndf/{ccy}?date=&sessions=1-20` | `tenors`, `expiries[{date,days,points,mid,lo,hi,n,usd}]`, `history[]`, `fixing` |

Currencies: BRL CLP COP CNY INR IDR KRW MYR PHP TWD ARS. A tenor is interpolated between the traded expiries, never
more than 40 days past the last. Implied yield: the rate that closes covered parity against USD OIS.

Limits: composite of trades, not a dealer's closing quote; a currency without trades is absent (CNY and ARS often).
KRW, TWD, INR, IDR and PHP settlement fixings have no free feed: a central-bank rate is shown, flagged `proxy`.
