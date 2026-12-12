# Conventions library: `dlib.py`

Function: **DLIB** (aliases SWDF, IRDD, IRDL). Static data, no network.

## Route (GET, public data)

`/api/dlib?q=&family=` (family OIS \| IRS \| FUT \| BOND; `q` = words that must all appear in id, name, currency or a
field) → `rows [{id, family, currency, name[pt,en], fields {index, fixed, float, day_count, frequency, fixing, spot,
payment_lag, calendar, bdc, contract, tick, quote, expiry, settlement, coupon, yield}, source (URL), checked}]`,
`families`, `fields` (labels pt/en), `checked`, `note`.

Entries (21): USD SOFR OIS, EUR €STR OIS, EUR EURIBOR 6M IRS, GBP SONIA OIS, JPY TONA OIS, CHF SARON OIS, B3 DI × pré,
B3 DI × IPCA, B3 DI1, CME SR3, CME ZQ, CBOT ZN, Eurex FGBL, UST note, UST bill, LTN, NTN-F, NTN-B, Bund, Gilt, JGB.
Each cites the administrator's or exchange's public document; `checked` = last comparison with it (2026-12-12).

## Limits

Market-standard terms only; a given trade's confirmation governs. Update by editing `ENTRIES` and `CHECKED`.
