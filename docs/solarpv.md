# PVMO: solar spot and module prices

Module `solarpv.py`, connector `sources/pvspot.py`, screen `functions/pvmo.ts`. Route `/api/pvmo` (public data; KV
`nrg:pv:*`, `pvmo:spot`, `pvmo:spot:history`).

## Weekly spot quotes (`spot`)

`date`, `rows[]` (stage, unit, item, currency, high, low, avg, chg_pct, chg), `headlines[]` (polysilicon, wafer, cell,
module) and `history` per item, read from InfoLink's public page (updated Wednesdays; cached 12 h). Only what the page
shows to anyone is read: padlocked rows are the paid tier, and the "Price History" chart is labelled premium, so its
numbers (present in the HTML) are not read; the history is the weeks this app has seen. robots.txt allows the page and
the terms of use ask that the source be cited. EnergyTrend's page was not used (its terms forbid republishing);
PVinsights' certificate does not verify; pvXchange answered HTTP 429.

## Statistics

| Series | Source | Unit |
| --- | --- | --- |
| US average shipment value | EIA, photovoltaic module shipments table 3 (monthly series ended in 2024-09; annual rows stop at 2021, later full years are summed from the months and marked computed) | US$/Wp |
| Brazil module imports (NCM 85414300) | Comex Stat | US$/kg FOB; US$/Wp estimated |
| China module exports (HS 854143) | UN Comtrade, annual | US$/kg FOB; US$/Wp estimated |
| World module cost | IRENA / Nemet via Our World in Data | US$/Wp |

US$/Wp estimated = US$/kg ÷ 20 W/kg (an approximation for framed glass crystalline modules), marked computed. These
are trade and shipment averages, not quotes. Daily indices are paid.
