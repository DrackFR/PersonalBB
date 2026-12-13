# DDISH — debt distribution history (`ddishist.py`)

UI: `<TICKER> DDISH` (`functions/debtpanels.ts`).

## Routes

| Route | Returns |
|---|---|
| `GET /api/ddis-hist/<ticker>` | `{market, currency, unit:"millions", rows[...], source}` |

Brazil: CVM ITR balance sheets, up to 12 quarters (st 2.01.04, lt 2.02.01, debentures and leases by label, cash,
net debt). US: the maturity ladder of each 10-K in XBRL companyfacts (needs the SEC user agent).

## Limits

Brazil shows the short/long split, not per-year maturities (those are read from the notes by `DDIS`). Debentures and
leases appear only when the company itemises them.
