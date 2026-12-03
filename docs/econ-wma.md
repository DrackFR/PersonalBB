# WMA: contributions analyzer (API and method)

WMA (World Macroeconomic Analyzer) shows how much each component of an index or aggregate adds to its change: CPI
divisions, GDP expenditure or supply components, payrolls by supersector and consumer spend by sector or channel.
Bars are the contributions of the children of the selected node, and the white line is the **published** headline.
The residual row shows any gap between the bars and the line. All data are public and keyless. Every answer
names its source: "Computed by PersonalBB using data from …" / "Calculado pelo PersonalBB com dados …".

| Module | Role |
|---|---|
| `wma.py` | the two routes, panel cache (kick-and-poll), response assembly: window, drill-down, residual row, legend values, titles |
| `wma_engine.py` | pure maths (no I/O): periods, rolling windows, formulas (A)–(G), `compute(panel, dim, tr, method)`, tree helpers |
| `wma_datasets.py` | catalogue (`DATASETS`) and one loader per dataset family; IBGE SIDRA and Eurostat (JSON-stat) clients; hardcoded weight tables (BLS relative importance, India 2012/2024 weights) |
| `sources/mospi.py` | MOSPI CPI API (India): 2012 base (groups and subgroups) and 2024 base (divisions) |
| `sources/statjp.py` | Statistics Bureau of Japan CPI CSV files, 2020 and 2025 bases |
| `sources/onsuk.py` | ONS (UK) MM23 CSV: CPI and CPIH indices, rates, weights and **official contributions** |
| `sources/census_retail.py` | US Census MRTS (history) and MARTS (advance report) xlsx files, not seasonally adjusted |
| reused, not changed | `sources/fred.public_many` (keyless fredgraph.csv), `sources/sdmx.jsonstat_series`, `sources/nyfed.xlsx_sheets`, `kvcache`, `net.cached_file` |

## 1. Routes

### `GET /api/econ/wma/datasets`

`{"datasets": [...], "dims": ["contribution", "growth", "level", "weight"], "transform_labels": {tr: [pt, en]}}`.
Each dataset has `id`, `title` [pt, en], `country` (ISO2; `EU` = euro area), `category` (Prices, Activity, Labor,
Consumer), `freq` (M, Q, D), `transforms`, `default_transform`, `dims`, `source`, `heat` (`inflation` | `growth`, the
colour scale of the heat map), `adj` (NSA, SA or empty), and `methods` / `default_method` (IN.CPI) or `groups`
(US.SPEND) where the dataset has them. When the Second Measure module is present, US.SPEND is listed with
`freq: "D"`, the daily transforms and `default_transform: "t91d"`.

### `GET /api/econ/wma?ds=&dim=&tr=&from=&to=&group=&tier=&method=&node=`

| Parameter | Values | Default |
|---|---|---|
| `ds` | a dataset id (case-insensitive) | required |
| `dim` | `contribution` (pp), `growth` (%), `level` (index / USD mn / thous.), `weight` (%) — those listed in the dataset's `dims` | `contribution` |
| `tr` | one of the dataset's transforms: `mom`, `yoy`, `qoq`, `saar`, `chg`, `t3m`; daily `wow`, `mom`, `qoq`, `yoy`, `t28d`, `t91d` | the dataset's default (`t91d` for daily spend) |
| `from`, `to` | `YYYY-MM-DD` (any day inside the period) | the last 60 months / 40 quarters / 180 days |
| `method` | `simple` or `exact` (IN.CPI only) | `simple` |
| `group` | `sector` or `channel` (US.SPEND only) | `sector` |
| `tier` | Second Measure tier (daily US.SPEND only), passed through | none |
| `node` | id of a node to drill into: its children become the bars and the node becomes the total line | the root |
| `poll` | ignored; the UI adds `poll=N` to repeat polls so each one has its own URL (§4) | none |

Bad parameters raise `ValueError` (HTTP 400) with a bilingual message: `pt … / en …`. When a dataset is not
ready, the route answers HTTP 200 with `status: "loading"`, `retry_after: 3` and empty `periods` / `nodes`; the UI
asks again. Unknown parameters are ignored. On a source failure with no cached copy, it answers `status: "error"` and gives the reason in `error`.

Answer (`status: "ok"`):

```
id, status, retry_after, title [pt, en], subtitle (root label [pt, en]), source_line [pt, en], freq, unit,
transform, dim, method (IN.CPI: simple|exact, else null), methods, group, groups, tiers, tier, node (selected root),
transforms, dims, heat, adj, range {first, last} (whole panel), periods [ISO dates of the window],
total {id, label, ticker, values},
nodes [{id, parent, label [pt, en], ticker, level (1 = child of the selected node), weight (latest weight in the
        window, %), weight_date, values [aligned with periods], children_count, is_residual, naics?, channel?}],
last {period, total, values {node id: value}}   — the latest period that has bars (legend values),
last_total {period, value}                       — the latest headline (can be one period after `last`, e.g. a flash),
notes [[pt, en]], source, ingested_at, stale, error, provisional_from?, advance_period?
```

Values are rounded to 5 decimals and weights to 4. Missing data is `null`, never zero. A missing month blanks every
change that needs it. The residual node has id `_resid`, label "Resíduo (arredondamento/outros)" / "Residual
(rounding/other)" and `is_residual: true`. For the UK the residual is ONS's own "rounding effect" series (id `RND`).
`nodes` lists the whole subtree under the selected node (all levels). The UI picks the level it draws through
`level` / `parent`.

## 2. Datasets (v1)

| id | Source (keyless) | Tree | Transforms | Contributions |
|---|---|---|---|---|
| BR.IPCA, BR.IPCA15, BR.INPC | IBGE SIDRA 7060/7062/7063 (Jan-2020 →) and 1419/1705/1100 (2012-2019); metadata from `servicodados.ibge.gov.br/api/v3/agregados/<t>/metadados` | general → 9 groups → subgroups → items (levels ≤ 3; sub-items left out) | mom, yoy | (B) IBGE monthly weight × monthly change; yoy by (C) |
| US.CPI | FRED NSA indices (CPIAUCNS + 8 major groups, fredgraph.csv) + BLS December relative importance 2014-2025 (hardcoded `US_CPI_RI`) | all items → 8 major groups | mom, yoy | (D/E) chain-linked at December |
| EA.HICP, DE.HICP, FR.HICP, IT.HICP, ES.HICP | Eurostat `prc_hicp_minr` (ECOICOP 2, `coicop18`, 2025=100), `prc_hicp_iw` (item weights ‰), EA: `prc_hicp_ctr` (official contributions to the annual rate) | all items → 13 divisions | mom, yoy | (D/E) with Eurostat's annual weights; EA yoy uses the official contributions where they are published |
| GB.CPI, GB.CPIH | ONS MM23 CSV | all items → 12 divisions + rounding effect | mom, yoy | official ONS contributions, no calculation |
| IN.CPI | MOSPI API, 2012 base, All India Combined, Jan-2013 … Dec-2025 (series ended) | general → 6 groups → subgroups (Food 12, Clothing 2, Misc 6) | mom, yoy | **simple** by default (as on the reference screen); `method=exact` = (A) |
| IN.CPI24 | MOSPI API, 2024 base, from Jan-2025 | general → 12 COICOP 2018 divisions (code 13 = division 12) | mom, yoy (from Jan-2026) | (A) with the weights of the PIB release of 12-Feb-2026 |
| JP.CPI | Stat Japan `zmi2020aa.csv` (2020 base) and `zmi2025aa.csv` (2025 base) | all items → 10 groups | mom, yoy | (A) per base, spliced: 2020 base through Dec-2025, 2025 base from Jan-2026 |
| US.GDP | FRED: BEA NIPA table 1.1.2 contributions (`…RY2Q224SBEA`) and growth (`…RL1Q225SBEA`, exports/imports `A020RL1Q158SBEA` / `A021RL1Q158SBEA`) | GDP → PCE (goods: durable, nondurable; services), GPDI (fixed: nonres, res; inventories), net exports (exports, imports), government (federal, state and local) | saar | official BEA |
| EA.GDP | Eurostat `namq_10_gdp`, EA21, SCA: `CON_PPCH_PRE`/`CON_PPCH_SM` (contributions), `CLV_PCH_PRE`/`CLV_PCH_SM` (growth) | GDP → final consumption (households+NPISH, government), GCF (GFCF, inventories), exports, imports | qoq, yoy | official Eurostat |
| BR.GDP | SIDRA 1846 (nominal, R$ mn) and 5932 (real yoy %), supply side | GDP → agriculture, industry (4), services (7), taxes | yoy | (F) PersonalBB approximation (labelled) |
| US.NFP | FRED CES levels (SA, thousands) | total nonfarm → private (goods 3, services 7), government | chg, mom, yoy | (G) levels |
| US.SPEND | Census MRTS + MARTS (NSA, US$ mn): **public proxy**, labelled "not card-transaction data" | sector: 13 NAICS sectors + sub-sectors; channel: online (NAICS 454) vs in-store (total − 454) | mom, qoq (3M/3M), yoy, t3m | (G) levels |
| US.SPEND (daily) | `personalbb_worker.secondmeasure.spend_index` when that module exists (see §5) | the module's tree | wow, mom, qoq, yoy, t28d, t91d | (G) on rolling windows |

CA.CPI (optional in the brief) is not in v1.

## 3. Formulas (`wma_engine.py`)

Notation: `w` weight (share of 1, or % where stated), `I` index level, `r` rate (%), `S` level (USD, jobs), `k` lag.

- **(A) Fixed-base Laspeyres**: `C_i = w_i · (I_i,t − I_i,t−k) / I_t−k` with base indices = 100. India 2024,
  Japan (per base) and India 2012 `exact` use it. It adds up exactly when the headline is the weighted mean of the
  published component indices (rounding aside).
- **(B) Monthly weights** (IPCA "peso mensal"): `C_i = w_i,t · r_i,t / 100`.
- **(C) Compounded monthly** (12-month IPCA): `C_i,12 = Σ_k c_i,k · Π_{j<k} (1 + π_j/100)`, where `π` is the
  headline's monthly change. It is exact because `Σ_i c_i,k = π_k` each month.
- **(D/E) Chain-linked with a December link** (US CPI, HICP): the path `t−k → t` is split at each link `L` inside it.
  Each piece adds `I_tot,L · w_i · (I_i,b − I_i,a) / I_i,L`, and the sum is divided by `I_tot,t−k`. A regime is
  `{start: position of the link, w: {node: share}}`. Fixed bases pass the link values explicitly:
  `link_tot = 100, link = {node: 100}`. A regime covers the periods after its link through the next link; a path
  that starts exactly at the first link uses that regime (US.CPI Jan-2015 MoM and Dec-2015 YoY are computed).
  `dec_regimes` ends the table with a regime that has no weights at December of the last weight year, so later
  periods get blank contributions and weights instead of last year's weights carried forward.
- **(F) Share × growth** (BR.GDP): `C_i = nominal_i,t−4 / nominal_GDP,t−4 · g_i,t`. Chain-linked volumes are not
  additive, so the residual shows the gap. The note labels it "PersonalBB approximation".
- **(G) Levels** (NFP, spend): `C_i = (S_i,t − S_i,t−lag) / S_tot,t−lag × 100`, with `S` = rolling sum over the
  window. It adds up exactly when the children cover the parent. Weight = the node's share of the comparison
  window. Monthly spend has a residual row: some sectors publish only part of their sub-sectors (444 → 4441 only,
  445 → 4451 + 4453, 446 → 44611, 448 → 4481 + 4482, 454 → 4541, channel ONLINE → 4541), so drilling into one shows
  parent − Σ children as the residual. A residual that is zero (or blank) in every period of the window, as at the
  top level, is left out. `chg` gives the change in units.
  Windows (window, lag): monthly spend mom (1,1), qoq (3,3), yoy (1,12), t3m (3,12); daily wow (7,7), mom (28,28),
  qoq (91,91), yoy (7,364), t28d (28,364), t91d (91,364). A missing value anywhere in either window blanks the
  result.
- **Simple** (IN.CPI default): `C_i = base weight_i · own growth_i / 100`. It does not add up to the headline (the
  white line is the published index, and the residual row shows the gap). The note says so.

Official contributions (`contrib:<tr>` series: ONS, BEA, Eurostat GDP, EA HICP yoy) win wherever they are published.
The formula fills the other periods.

## 4. Loading and caching (kick-and-poll)

- Raw source pulls are cached in kv under `wma:src:…`:
  - SIDRA, one key per table × year × code set: 12 h for recent years, 30 days for closed years; metadata 7 days.
  - Eurostat: 12 h.
  - MOSPI: 12 h; closed years and months older than a quarter, 30 days.
  - Large files go through `net.cached_file`: mm23.csv (~23 MB), the Census xlsx files and the Stat Japan CSV, all
    12 h.
  - FRED uses its own `fred:many:` keys.
- The computed panel (tree plus aligned series) is cached under `wma:panel:v1:<ds>:<group>:<tier>` for 6 h
  (daily spend from the Second Measure module: `wma:sm:panel:v1:…`, its own kv namespace for the ASK policy). Every
  dim / transform / window / node / method is computed from it on request, which takes milliseconds.
- A request waits up to `BUDGET` = 8 s for a missing panel (under the 10 s after which the UI's API client counts an
  answer as slow and marks the worker link degraded). A slower build continues in a thread (one per key), and the
  route answers `status: "loading", retry_after: 3`. The UI polls again with `poll=N` added (ignored by the worker), so
  its view cache never answers a repeat poll with the earlier "loading" copy marked as stale. Cold SIDRA queries took about 55 s for IPCA on
  2026-12-03 (15 year × table queries on 4 threads; SIDRA answers an uncached query in up to ~80 s, so the timeout is
  120 s). The first IN.CPI load (13 MOSPI years) also exceeded 20 s. Later loads were instant.
- An expired panel is served at once with `stale: true` while a refresh runs in the background, and no new refresh
  starts within `RETRY_AFTER` = 120 s of the last one. A failed build without a copy answers `status: "error"` and is
  not retried for 120 s. In fixtures mode, nothing is fetched.
- A source that changes shape raises inside the loader. That error is turned into a `SourceError("WMA", …)`, so the
  stale copy survives.

## 5. Second Measure hook (daily consumer spend)

If `personalbb_worker/secondmeasure.py` exists and exposes `spend_index(group_by, tier, start)`, US.SPEND switches to
it (`wma_datasets.second_measure()`). If the import fails or the function is missing, the Census proxy stays.

Expected return value:

```
{"nodes": [{"id", "parent" (None for the single root), "label" ([pt, en] or str), "naics"?, "channel"?}],
 "daily": {node id: [[YYYY-MM-DD, value, provisional?: bool], …]},
 "tiers"?: [...], "tier"?: str, "title"?: str, "source"?: str, "ingested_at"?: iso, "stale"?: bool}
```

`start` is about 4.3 years before today (enough for a T91D-YoY over three years). A missing day stays missing. The
earliest provisional day is returned as `provisional_from`. The daily path is covered by a unit test with synthetic
data (`test_wma.RouteTests.test_second_measure_daily_path`). A synthetic (DEMO) feed is marked DEMO in the title,
the notes, the status-bar source (which the CSV / Excel export header lines copy) and the export file name
(`DEMO_WMA_…`), so its numbers never leave the screen looking like real data.

## 6. Tickers

`ticker` names the series behind each node, in the form `<SOURCE>:<id>`:

- `SIDRA:<table>/<c315 code>`
- `FRED:<id>`
- `ESTAT:<dataset>/<geo>/<code>`
- `ONS:<CDID>`
- `MOSPI:2012/<id>` and `MOSPI:2024/<code>`
- `STATJP:<code>`
- `CENSUS:MRTS/<NAICS>`
- `SM:<id>`

When the series depends on the view, a node can carry `tickers` keyed by `dim:tr` or `dim`. For example, ONS
`contribution:yoy` = WUMA and `contribution:mom` = WULE, and the EA HICP yoy contribution is `prc_hicp_ctr`.

## 7. Live verification (sandbox, 2026-12-03)

| Dataset / view | Latest bars | Headline | Σ level-1 bars | Residual | Reference |
|---|---|---|---|---|---|
| IN.CPI yoy simple, to=2025-03 | Mar-25 | 3.337 | Food 1.323, Misc 1.414, Housing 0.305, Clothing 0.171, Pan 0.059, Fuel 0.097 | −0.033 (simple) | screen: 1.323 / 1.414 / 0.305 / 0.171 / 0.059 / 0.101, total 3.337 (Fuel index revised 178.4 → 178.3 after the screen) |
| IN.CPI yoy exact, to=2025-03 | Mar-25 | 3.337 | 3.355 | −0.018 | 1-decimal indices |
| US.CPI yoy | Sep-26 | 3.738 | 3.738 | 0.00001 | exact chain-linking; Oct-26 YoY blank (no Oct-25 index) |
| US.CPI mom | Oct-26 | 0.169 | 0.169 | 0.0001 | |
| EA.HICP yoy | Oct-26 | 4.030 | 4.020 | 0.010 | official ctr; Nov-26 flash 3.683 in `last_total` |
| DE / FR / IT / ES HICP yoy | Oct-26 | 2.863 / 3.746 / 5.567 / 4.913 | 2.861 / 3.743 / 5.584 / 4.918 | 0.002 / 0.002 / −0.018 / −0.004 | 2-decimal indices |
| GB.CPI yoy / mom | Oct-26 | 3.6 / 0.5 | 3.58 + RND 0.02 | official | ONS D7G7 |
| GB.CPIH yoy | Oct-26 | 3.7 | 3.69 + RND 0.01 | official | |
| BR.IPCA yoy / mom | Oct-26 | 4.63 / 0.14 | 4.618 / 0.144 | 0.012 / −0.004 | IBGE |
| BR.IPCA15 yoy | Nov-26 | 4.64 | 4.648 | −0.008 | |
| BR.INPC yoy | Oct-26 | 4.49 | 4.496 | −0.006 | |
| IN.CPI24 yoy | Oct-26 | 6.083 | 6.084 | −0.002 | MOSPI published 6.09 |
| JP.CPI yoy | Oct-26 | 2.328 | 2.327 | 0.001 | Dec-25 2.13, Nov-25 2.90, Oct-25 2.99 (2020 base) |
| US.GDP saar | 2026Q3 | 4.3 | PCE 2.78, GPDI 3.74, NX −3.21, Gov 0.97 = 4.28 | 0.02 | BEA rounding |
| EA.GDP qoq / yoy | 2026Q2 | 0.64 / 1.2 | 0.65 / 1.20 | −0.01 / 0.00 | Q3 flash total only (0.41) |
| BR.GDP yoy | 2026Q3 | 1.1 | 1.079 | 0.021 | approximation (F) |
| US.NFP chg / yoy | Oct-26 | 165 / 0.559 | 159 + 6 / 0.559 | — (exact) | |
| US.SPEND yoy / t3m, sector | Oct-26 (advance) | 6.913 / 6.346 | 6.913 / 6.346 | — (exact) | 13 sectors |
| US.SPEND yoy / t3m, channel | Oct-26 | 6.913 / 6.346 | online 1.669 + in-store 5.244 | — | |

Samples of the real answers (each under 70 KB) are kept outside the repo by the session that produced them.

## 8. Upkeep

- **Every January**, after the BLS publishes the December relative importance table, add a row to `US_CPI_RI`. In
  the order SAF, SAH, SAA, SAT, SAM, SAR, SAE, SAG: food and beverages, housing, apparel, transportation, medical
  care, recreation, education and communication, other goods and services. Without the row, the new year's
  contributions and weights are blank (never last year's weights carried forward) and a note on the panel says the
  table has no weights for that year yet. bls.gov refuses generic clients, so the values are read from the published table.
- India 2024-base weights (`IN24`) come from the PIB release of 12-Feb-2026. Update them if MOSPI revises them.
- Japan: when Stat Japan stops updating the 2020-base file, nothing changes (the 2025 base is used from Jan-2026).
  A 2030 base would need a new `statjp.URLS` entry and a new splice part.
- Census: the advance month (MARTS) has no estimate for the starred sub-sectors (4413, 4441, 4453, 44611, 4481/4482,
  4523, 452311, 452319, 4541). Those stay blank until the MRTS file has the month.
