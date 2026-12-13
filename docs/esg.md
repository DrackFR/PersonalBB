# ESG: published assessments and what a company reports

Module `esg.py`, screen `functions/esg.ts`, connector `sources/esgratings.py`. `<TICKER> ESG [NOTAS | DECLARADO]`.

## Published assessments: `GET /api/esg/<ticker>/scores`

| Block | Source | Terms |
| --- | --- | --- |
| `wba` | World Benchmarking Alliance, Social Benchmark 2024 data set (one xlsx, ~2,000 companies, assessments 2021-2024): score of 20 and its areas (human rights /8, decent work /6, ethics /4), sector peers with `rank`, `percentile`, `average`, `median` (computed) | CC BY 4.0 |
| `sbti` | Science Based Targets initiative, `companies-excel.xlsx`: near-term, long-term and net-zero status, class and year | personal and non-commercial use with credit and link |
| `iss` | ISS Governance QualityScore deciles (1 = lowest risk) from Yahoo's `assetProfile`; none for B3 listings | unofficial endpoint, personal use |

A company is matched by ISIN issuer code (B3: `BR` + ticker root), then LEI, then normalised name. A company a source
does not cover has `covered: false`; a source that fails is null with the reason in `errors`. KV `esg:wba:1`,
`esg:sbti:1` (parsed rows, 30 days).

### Not read (checked 2026-12-12)

| Provider | Why |
| --- | --- |
| Sustainalytics | Yahoo's `esgScores` module no longer returns anything; the company pages forbid copying |
| MSCI ESG ratings | terms forbid bots and automated extraction |
| CDP scores | terms forbid scraping and text/data mining |
| S&P Global CSA | the site refuses automated requests (403) |
| ISE B3 company scores | iseb3.com.br terms forbid robots and derived data (index membership still comes from B3) |

## What the company reports: `GET /api/esg/<ticker>`

| Field | Content |
| --- | --- |
| `market`, `name`, `year` | BR or US; the form year the tables came from |
| `diversity` | B3 only, from CVM's Formulário de Referência: `board_gender`, `board_race`, `board_pcd`, `staff_gender`, `staff_race`, `staff_pcd`, `staff_age`, `region_gender`, `region_race`; each row has the declared counts, `n` and a computed share |
| `indexes[]` | ISEE, ICO2, IGCX, IGNM, ITAG: `member` (true, false, or null when the portfolio could not be read) |
| `climate_trace` | emissions of the assets linked to the company |
| `ghgrp` | US facilities under the company's name (see [emissions.md](emissions.md)) |
| `scores` | always null: assessments are at `/scores` |

No ESG score is computed. Shares are over those who answered; "no answer" is shown apart. US companies have no
comparable free structured diversity data (the SEC's human capital disclosure is free text). KV
`esg:fre:<version>:<cnpj>:<year>`.
