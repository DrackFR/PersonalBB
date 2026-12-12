# WFII — US portfolio flows by country (`wfii.py`)

UI: `WFII [HOLD|IN|OUT]`, click a country for its history (`functions/wfii.ts`). B3 foreign flow is `FLOW`.

## Routes

| Route | Returns |
|---|---|
| `GET /api/wfii` | `{holders{month,rows,total,official}, inflows{month,assets,rows,total}, outflows{...}, sources, note}` |
| `GET /api/wfii/country?name=` | `{country, inflows{fields,rows}, outflows{...}, treasury_holdings[[month,bn]]}` |

## Sources

US Treasury TIC (`sources/tic.py`): slt_table5 (holders, US$ bn), slt_table1 (long-term US securities held by
foreigners, US$ mn) and slt_table2 (foreign securities held by US residents). Keyless, monthly, about two months of lag.

## Limits

Countries are those of the custodian or counterparty, not necessarily the final owner. The last 37 months are kept.
