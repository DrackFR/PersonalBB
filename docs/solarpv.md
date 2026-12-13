# PVMO: solar module prices

Module `solarpv.py`, screen `functions/pvmo.ts`. Route `/api/pvmo` (public data; KV `nrg:pv:*`).

| Series | Source | Unit |
| --- | --- | --- |
| US average shipment value | EIA, photovoltaic module shipments table 3 (monthly series ended in 2024-09; annual rows stop at 2021, later full years are summed from the months and marked computed) | US$/Wp |
| Brazil module imports (NCM 85414300) | Comex Stat | US$/kg FOB; US$/Wp estimated |
| China module exports (HS 854143) | UN Comtrade, annual | US$/kg FOB; US$/Wp estimated |
| World module cost | IRENA / Nemet via Our World in Data | US$/Wp |

US$/Wp estimated = US$/kg ÷ 20 W/kg (an approximation for framed glass crystalline modules), marked computed. These
are trade and shipment averages, not spot quotes: daily polysilicon, wafer and cell indices are paid.
