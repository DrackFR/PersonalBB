# EMIS, EMNA, EMIT: emissions

Module `emissions.py`, screen `functions/emis.ts`, US facilities in `sources/ghgrp.py`.

| Route | Parameters | Main fields |
| --- | --- | --- |
| `/api/emis/regions` | `code` (ISO3 or `OWID_…`, default `OWID_WRL`) | `regions[]`, `countries[]` (40 largest), `selected`, `sectors[]`, `year`, `codes[]` |
| `/api/emis/na` | | `countries[]` (USA, CAN, MEX with sectors), `us` (GHGRP by state, sector, parent), `prices[]` |
| `/api/emit` | `q`, `sector` | `year`, `parents[]`, `facilities[]`, `by_sector[]`, `by_state[]`, `total_t` |
| `/api/emit/<ticker>` | | `company`, `parents[]` matched, `facilities[]`, `co2e_t`, `by_sector[]`, `by_state[]` |

All public data. KV: `nrg:ghg:<slug>`, `nrg:ghgrp`.

* **Totals**: all greenhouse gases in CO2e including land use (Jones et al.); **sectors**: Climate Watch, one year
  behind; both through Our World in Data.
* **US companies**: EPA GHGRP facilities above 25,000 t CO2e a year, direct emissions only, summed by parent weighted
  by the ownership share it reports (computed). Biogenic CO2 is excluded.
* **Ticker match**: the company's registered name against the parents' names, legal suffixes dropped and spaces
  ignored; a longer parent name counts only when the company's name has two words or more. The matched names are shown.
* **Limits**: US only for companies; assets elsewhere are in `<ticker> CO2` (Climate TRACE).
