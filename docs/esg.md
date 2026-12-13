# ESG: what a company reports

Module `esg.py`, screen `functions/esg.ts`. Route `/api/esg/<ticker>` (public data; KV `esg:fre:<version>:<cnpj>:<year>`).

| Field | Content |
| --- | --- |
| `market`, `name`, `year` | BR or US; the form year the tables came from |
| `diversity` | B3 only, from CVM's Formulário de Referência: `board_gender`, `board_race`, `board_pcd`, `staff_gender`, `staff_race`, `staff_pcd`, `staff_age`, `region_gender`, `region_race`; each row has the declared counts, `n` and a computed share |
| `indexes[]` | ISEE, ICO2, IGCX, IGNM, ITAG: `member` (true, false, or null when the portfolio could not be read) |
| `climate_trace` | emissions of the assets linked to the company |
| `ghgrp` | US facilities under the company's name (see [emissions.md](emissions.md)) |
| `scores` | always null |

No ESG score is computed. Agency ratings (MSCI, Sustainalytics, ISS, S&P) are paid. Shares are over those who
answered; "no answer" is shown apart. US companies have no comparable free structured diversity data (the SEC's human
capital disclosure is free text).
