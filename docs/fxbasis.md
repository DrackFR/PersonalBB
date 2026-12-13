# XCCY / FXFA / EFP: cross-currency basis, parity arbitrage, futures versus spot

Worker `fxbasis.py` (uses `fxrates.py`), UI `fxderiv.ts`. Keyless: DTCC SDR, CME futures via Yahoo, B3.

| Route (public) | Returns |
|---|---|
| `GET /api/fxbasis/xccy?date=` | `tenors`, `rows[{ccy,pair,traded{tenor:{bp,n,session}},implied{tenor:{bp,rate,forward}},forward_source,family}]` |
| `GET /api/fxbasis/xccy/{ccy}?sessions=2-40` | `traded[{date,bp,n}]`, `implied[{date,bp}]` |
| `GET /api/fxbasis/fxfa/{pair}?date=&source=AUTO\|B3\|CME\|SDR&family=AUTO\|OIS\|GOV\|MM` | `spot,forward_source,available,family,curves,expiries,rows[{tenor,days,r_usd,r_ccy,market,parity,parity_traded,implied,basis_bp,traded_basis_bp}]` |
| `GET /api/fxbasis/efp?date=` | `groups[{ccy,pair,root,family,contracts[{contract,expiry,days,spot,outright,future,bid,ask,volume,oi,efp,efp_fair,rich,basis_bp,n_bars}]}]` |

Basis: the rate the forward implies for the non-dollar currency, given the dollar rate of the same family, minus that
currency's own rate, in bp a year (simple up to one year, compounded beyond). CME points are the median of future
minus spot over matched 15-minute bars of the last day; contracts with fewer than 5 matched bars are not interpolated.
The implied history (kv `fxfix:xccyhist`) builds up with each XCCY run.

Limits: traded basis is DTCC cross-currency swaps (no USDBRL basis swaps: B3's curve gives the implied figure); the
negotiated EFP price is not published; futures are delayed about 10 minutes; no dealer forward quotes. Fixtures mode
uses synthetic futures and, where there is no fixture history, a synthetic spot.
