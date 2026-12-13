# ISLM — Islamic finance (`islm.py`)

UI: `ISLM` (`functions/macroboards.ts`).

## Routes

| Route | Returns |
|---|---|
| `GET /api/islm` | `{rows[{symbol,group,last,d1_pct,...}], groups, malaysia{rates,opr,latest,spread_bp}, reports[], sources, notes}` |

## Sources

TradingView quotes (sukuk and sharia-compliant ETFs, sharia and Gulf indices), Bank Negara Malaysia Open API
(Islamic interbank rates and OPR, `sources/bnm.py`), links to the IIFM, IFSB and SC Malaysia reports.

## Limits

Sukuk issuance and outstanding are published only as PDF reports. Some symbols have thin trading; quotes are delayed.
