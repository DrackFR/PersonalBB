# FCI and CLI — conditions, leading indicators, surveys (`fcicli.py`)

UI: `FCI`, `CLI [SURVEYS]` (alias `LEAD`), `IFMO` (opens the surveys) (`functions/condcli.ts`).

## Routes

| Route | Returns |
|---|---|
| `GET /api/fci` | `{series[{id,name_pt,name_en,last,last_date,chg_3m,percentile,obs,source,error}], window_years}` |
| `GET /api/cli` | `{rows[{code,cli,cli_month,cli_chg_3m,phase,business,consumer,...}], sources, note}` |
| `GET /api/bizsurvey` | `{rows[{id,group,zero,last,last_date,prev,chg,chg_3m,percentile,obs}], note}` |

## Sources

* FRED keyless CSV (through `sources/fred.py`): NFCI, ANFCI, STLFSI4, KCFSI, Empire, Philadelphia, Dallas, CFNAI,
  Michigan sentiment. ECB data API: CISS.
* OECD SDMX DF_CLI: composite leading indicator (LI), business (BCICP) and consumer (CCICP) confidence.
* ifo spreadsheet (`sources/ifo.py`). China official PMI: NBS through DBnomics (can be months behind; flagged stale
  after 75 days).

S&P Global and Caixin PMIs are licensed and not included.
