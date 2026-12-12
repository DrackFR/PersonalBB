# AGRI / CCAL: agriculture fundamentals

Worker `agri.py`, `agri_calendar.py`; sources `usda_wasde.py`, `conab_surveys.py`, `sidra_lspa.py` (new) and the existing
`usda_psd.py`, `wbpink.py`, Comex Stat, Yahoo futures, ANP. UI `agri.ts`, `agri-core.ts`, `agri.css`. All keyless.

Commands: `AGRI [crop] [BR|MKT|CAL] [region]`, aliases `AGSD`, `AGGP`; `CCAL [crop]`. Crops: SOJA MILHO TRIGO ARROZ ALGODAO
CAFE ACUCAR ETANOL BOI SUINO FRANGO FARELO OLEO (English words work). `BRAZIL` is the WASDE region; `BR` / `BRASIL` the tab.

## Routes (all public)

| Route | Returns |
|---|---|
| `GET /api/agri` | `crops[{key,pt,en,balance,brazil,market,calendar}]` |
| `GET /api/agri/calendar?crop=` | `windows[{crop,country,region,season,plant[],harvest[],source,approx}]`, `month`, `sources[]` |
| `GET /api/agri/<CROP>/balance?region=` | `wasde{releases,regions,region,world,us,summary}`, `psd{years,world,countries}`, `conab{rows,unit}`, `errors` |
| `GET /api/agri/<CROP>/brazil` | `conab{year,survey,brazil,states,paths,units}`, `species` (coffee), `cane`, `lspa{months,covers}`, `errors` |
| `GET /api/agri/<CROP>/market` | `prices[{product,unit,level,average,states,last,mom}]`, `futures[]`, `pink[]`, `exports{month,ytd,r12,series}`, `parity` (ethanol), `errors` |

Each block carries `source`, `url`, `ingested_at`, `stale`; `fixture` is true in fixtures mode. Missing values are null.

## Computed here

- Stocks-to-use: world = ending / domestic use; country = ending / total use, or / (domestic + exports).
- Revision = latest WASDE value minus the previous file's value, same region, year and attribute.
- Brazil price of a month = simple average of the states with a price (not an official national price).
- Export pace: complete months only; year to date against the same months a year before.
- CONAB yield = production / area; cane ethanol = anhydrous + hydrous.

## Limits

- WASDE CSVs hold one report each; months without a report have no file and are skipped.
- PSD (coffee, sugar, meats) has latest values only, so no revisions.
- CONAB producer coffee price stops in 2026-02 and wholesale coffee covers ES only; the wholesale sugar series ends
  2026-01. Months older than 3 are marked as stopped.
- CEPEA/ESALQ indicators are not downloaded (CC BY-NC; no open data file). UNICA is not used.
- CONAB cane survey has no corn ethanol.
- The crop calendar is a static table of usual windows (CONAB 2022, USDA NASS 2010); coffee and cane are approximate.
- USDA weekly export sales are not used.
