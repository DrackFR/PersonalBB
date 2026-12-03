# ECST: World Economic Statistics, API and method

ECST is the World Economic Statistics function. On the left, a country's concept tree (Key Indicators, National
Accounts, Prices, Labor Market … Surveys/Cyclical Indicators → Consumer Confidence …). On the right, the selected
concept as a table: rows are sections and series, columns are periods (newest first). Above the table are the source,
the transformation, the period range and the frequency. For the University of Michigan survey there are also the tabs
All Respondents / By Region / By Age / By Income Bracket / By Gender / By Education.

The worker side has three modules:

| Module | Role |
|---|---|
| `wes.py` | the five routes, the fetch layer (one job per provider, run in a small pool), periods, aggregation, transformations, the table |
| `wes_trees.py` | the US and BR concept trees, the generic tree for any other country (OECD + IMF WEO + World Bank), the country list, units |
| `sources/umich.py` | University of Michigan Surveys of Consumers: main-site CSVs, data archive, demographic subsets, ticker grammar |
| reused, unchanged | `sources/fred.py` (`public_many`, keyless graph CSV), `sources/bcb.py` (`series`, SGS date-range form), `ecst.py` (`ipea_series`, `imf_series`, `search`, `norm`), `sources/worldbank.py` (`series`), `sources/oecd.py` (`FLOWS`, `API`), `sources/sdmx.py` (`sdmx_series`, `period_date`, `to_float`) |

`ecst.py` changed in one line only: `IPEA_API` now uses `https://www.ipeadata.gov.br/api/odata4`.

Every source is public and keyless. Every answer names its sources (`sources`, `notes`). Models and proxies say so in
their labels ("GDPNow, Atlanta Fed (model nowcast)", "Smoothed recession probability (model)", "Consumer sentiment
(UMich, FRED copy, 1-month delay)"). A missing value is `null` with the reason in `error` or `note`, never zero.

## 1. Routes

All are GET, read-only, and serve public data only (ASK class `public`, kv namespace `wes`).

### `GET /api/econ/wes/countries`

```
{countries: [{code: "US", iso3: "USA", label: [pt, en], region, curated: true|false, sources: ["fred", "umich", …]}],
 default: "US"}
```

There are 46 countries. US and BR have curated trees (`curated: true`). The other 38 OECD members plus AR, CN, IN, ID,
ZA, SA and the euro area (`EA`) use the generic tree. For the euro area the OECD code is `EA20`, the IMF code is `EURO`
and the World Bank code is `EMU`.

### `GET /api/econ/wes/tree?country=US`

`country` takes ISO-2, ISO-3 or an alias (`USA`, `EUA`, `Brasil`, `UK`, `EURO`, `EA20`). The default is US.

```
{country: "US", iso3: "USA", label: [pt, en], curated: true, default_node: "key", count: 334,
 sources: [{id: "fred", name, label: [pt, en], url, attribution, licence?}, …],
 breakdowns: [{id: "all", label: [pt, en]}, {id: "region", …}, …],      // only when the tree has UMich series
 tree: [Group]}

Group = {id: "surveys.consumer", label: [pt, en], children: [Group | Leaf], sources: ["umich", "fred", "oecd"],
         default_source: "umich" | "all" | <id>, count: <leaves below>, breakdowns?: [...],
         unavailable?: [pt, en],     // concept with no free source: the node stays, empty, with the reason
         note?: [pt, en]}
Leaf  = {id: "surveys.consumer.indicators.finances.pago_r", label: [pt, en],
         series: {source: "umich", id: "pago_r", ticker: "UMICH:PAGO_R", unit: "% Bal", unit_pt: "% saldo",
                  chg: "pct" | "pp", freq: "D"|"W"|"M"|"Q"|"A", sa: false,
                  components?: 13,          // UMich: number of answer-share rows under it in the table
                  memo?: true, note?: [pt, en], oecd?: [alias, key], weo?, wb?, country?}}
```

- Ids are dotted paths of slugs, unique within a country. The same series can sit under two concepts, for example
  PAYEMS under Key Indicators and Labor Market.
- `chg` tells the table how to show changes. With `pct` (levels, indexes, money), changes are % changes. With `pp`
  (rates, balances, diffusion indexes, shares), changes are differences and `ann` is empty.
- Tickers can be opened in SERIES: `FRED:<id>`, `SGS:<code>`, `IPEA:<code>`, `OECD:<FLOW>.<key>`,
  `IMF:<IND>.<ISO3>` and `WB:<IND>.<ISO3>` are already understood by `/api/series/<id>`. `UMICH:` tickers are served
  by `/api/econ/wes/series` (below).

### `GET /api/econ/wes/table`

| Parameter | Values | Default |
|---|---|---|
| `country` | ISO-2 / ISO-3 / alias | `US` |
| `node` | a tree id; a group shows its children, a leaf shows itself | the first category (`key`) |
| `source` | `all` or a source id (`fred`, `umich`, `sgs`, `ipea`, `oecd`, `imf`, `wb`; display names are accepted too) | the node's `default_source` (Consumer Confidence: `umich`; a single-source node: that source; otherwise `all`) |
| `breakdown` | `all`, `region`, `age`, `income`, `gender`, `education` (UMich nodes only; forces `source=umich`) | `all` |
| `tr` | `value`, `mom` (period over period), `yoy` (year over year), `diff` (difference), `ann` (annualised % change) | `value` |
| `from`, `to` | `YYYY-MM`, `YYYY-Qn` (or `YYYYQn`), `YYYY` (a year or quarter given as `to` means its last period) | `to` = the latest period with data; `from` = 12 months, 8 quarters or 6 years earlier |
| `freq` | `M`, `Q`, `A` | the most common native frequency of the node's rows (daily and weekly count as M) |
| `components` | `1` / `0`: the UMich answer-share rows under each variable | `1` |

```
{country, country_label: [pt, en],
 node: {id, label, path: [[pt, en], …]}, title: [pt, en],                 // "Surveys/Cyclical Indicators › Consumer Confidence"
 source: {id, label}, sources: [{id, label, name}], breakdown, breakdowns: [{id, label}],
 transformation: {id, label: [pt, en], adjustment: "SA" | "NSA" | "mixed"}, transformations: [...],
 frequency: {id, label}, frequencies: [...], from: "2025-03", to: "2025-04",
 periods: ["2025-04", "2025-03"], period_labels: [["abr 2025", "Apr 2025"], …],   // newest first
 rows: [Row], legend: [{mark, label: [pt, en]}], notes: [[pt, en], …],
 errors: {<source id>: message}, ingested_at, stale, fixture}

Row (section) = {id, label, depth, parent, kind: "section", count, has_children, expanded, unavailable, note,
                 values: [null, …]}
Row (series)  = {id, label, depth, parent, kind: "series", ticker, series_id, source,
                 unit: [pt, en],            // unit of the numbers shown (after the transformation)
                 unit_native: [pt, en], magnitude_flag: bool,   // true = unit differs from the table's first series ("*")
                 freq, freq_native, sa, chg, values: [number|null], flags: [null|"proj"|"prelim"|"partial"|"gap"],
                 decimals, last: "2026-10", error, note, has_children, expanded,
                 component?: true,          // UMich answer share under its variable
                 group?: "all" | "a1834" …}  // UMich breakdown band
```

Errors and status codes:

- An unknown country, node, source, breakdown, transformation, frequency or period gives 400, with a pt / en message.
- A breakdown on a node without UMich series also gives 400.
- A provider failure does not fail the table. The provider's rows keep `values` null and carry `error`, and
  `errors[source]` repeats the message. This includes a 200 answer that cannot be parsed (an OECD HTML or XML error
  page, a truncated body: "OECD answer is not valid SDMX-JSON", and the stale cached copy is served when there is
  one) and any unexpected failure of one provider's fetch job.

### `GET /api/econ/wes/search?country=US&q=consumer sentiment`

This searches the tree: labels in pt and en, tickers, ids and the labels of the ancestors, accents ignored. An exact
ticker match ranks first, then label matches, then path matches, with leaves before groups.

```
{country, query, count, results: [{id, label, path, kind: "series"|"group", ticker, source, unit, freq}],   // max 50
 econ: null | {results: [...ECON search rows...], errors}}
```

When the tree has fewer than three hits and the text has at least three characters, the route also runs the ECON
search (`ecst.search`: BCB catalogue, Ipeadata, FRED, World Bank, DBnomics…) and returns its results under `econ`.

### `GET /api/econ/wes/series?ticker=UMICH:PAGO_R_A1834&years=10&freq=M`

This route serves a University of Michigan series for charts, in the SERIES shape: `{id, label, label_pt, unit,
unit_pt, freq, obs: [{date, value}], source, url, attribution, ingested_at, stale, error}`.

- A band that exists only quarterly (age 35-44, income quartiles, graduate studies) or only yearly (income quintiles)
  is served at that frequency.
- Any other prefix gives 400 and points to `/api/series/<id>`.

## 2. Trees

### United States (334 leaves: FRED 265, UMich 57, OECD 3, IMF 9; 283 distinct tickers)

The tree has 18 categories, in the order of the reference screen:

- Key Indicators, National Accounts (GDP)
- Prices (consumer, alternative core, producer and trade, inflation expectations)
- Labor Market, Retail & Wholesale, Industrial, Manufacturing & Trade Inventories, Services
- Whole Economy Activity (CFNAI, WEI, Philadelphia Fed coincident index, BBK, GDPNow, St. Louis nowcast, recession
  models, NBER)
- Surveys/Cyclical Indicators
- Housing and Real Estate, Personal/Household, Intl Trade & BoP, Government Finance & Debt, Monetary Sector,
  Financial Indicators, Demographics
- IMF WEO

Every FRED id answered on 2026-12-03. Discontinued copies were avoided; for example the FRED copies of the OECD
confidence indexes stop in 2024-01, so the OECD indexes are read directly.

Surveys/Cyclical Indicators holds:

- **Economic Sentiment:** OECD composite consumer and business confidence (direct SDMX), and economic policy
  uncertainty (monthly, daily).
- **Business Conditions:** Philadelphia, New York, Dallas and Chicago Fed surveys.
- **Consumer Confidence:** University of Michigan (default source), laid out like the reference screen:
  - Survey of Consumers Headline › Q1 1966=100: ICS, ICC, ICE.
  - Survey Indicators: Personal Finances (11), Savings and Retirement (5), Economic Conditions (6), Unemployment,
    Interest Rates, Prices, Government Expectations (5), Household Durables and Vehicle Buying Conditions (4), Home
    Buying and Selling Conditions (5).
  - Memo: sentiment by income third, age and region.
  - Political Party Identification: unavailable, see §4.
  - Other Sources: FRED's copies of UMCSENT and MICH, and OECD CCICP.
  - Note: the Conference Board index is paid and not included.
- **Housing Market Survey:** UMich home buying and selling conditions and home price expectations. The NAHB index is
  published only as a binary .xls and is not included.
- **Financial Conditions:** NFCI and its sub-indexes, St. Louis and Kansas City stress indexes.
- **Leading, Lagging, Coincident:** free stand-ins for the components. They are labelled as such; there is no paid
  index.
- **Federal Reserve Surveys:** includes the Kansas City Fed labor market indicators. The Richmond and Kansas City
  manufacturing surveys publish only spreadsheets and are noted as not included.
- **Senior Loan Officer Opinion Survey.**
- **ICSC Chain Store Sales** and **Johnson Redbook:** shown with `unavailable` ("no free source").
- **Government Conditions:** UMich opinion of government economic policy, and EPU.

### Brazil (142 leaves: SGS 104, Ipeadata 24, OECD 3, FRED 2, IMF 9)

The tree has the same categories. Series come from BCB SGS (IBGE, FGV, Fipe, BCB) and from Ipeadata (CNI, CNC,
Fecomercio-SP, FGV construction, Novo Caged, PIM/PMC/PMS seasonally adjusted).

- SGS labels were checked against the BCB open-data catalogue titles on 2026-12-03. Five were corrected:
  - 16121 = core by exclusion EX2
  - 7384 = car sales by dealers
  - 1378 = total vehicle sales
  - 21112 = household default on non-earmarked credit
  - 4649 = consolidated public sector primary NFSP, monthly
- Codes absent from that catalogue come from the curated `br_concept_tree.json` research and were checked live
  (values and dates are plausible).
- The CNC debt survey shares are 0-1 fractions in Ipeadata and are labelled "Share (0-1)", not %.
- Not included: the FGV IBRE confidence indexes (paid; noted on the Consumer Confidence node) and the Ibovespa (not in
  SGS; noted on Financial Indicators).

### Any other country (generic tree: 47 leaves)

The generic tree draws on three sources:

- **OECD** (SDMX, keys with the country code):
  - CLI `{C}.M.LI|CCICP|BCICP.IX._Z.AA.IX._Z.H`
  - CPI `{C}.M.N.CPI.PA|IX._T|_TXCP01_NRG.N.GY|_Z`
  - harmonised unemployment `{C}.UNE_LF_M.PT_LF_SUB._Z.Y._T.Y_GE15._Z.M`
  - quarterly GDP `Q.Y.{C}.S1.S1.B1GQ._Z._Z._Z.PC.L.G1|GY.T0102`
  - long and short rates and share prices `{C}.M.IRLT|IR3TIB|SHARE.PA|IX._Z._Z._Z._Z.N`
  - production and retail volume `{C}.M.PRVM|TOVM.IX.BTE|C|G47.Y._Z._Z.N`
- **IMF WEO** (annual, projections flagged): growth, inflation (average and end of period), unemployment, current
  account, government balance and gross debt, nominal GDP, GDP per capita.
- **World Bank WDI:** population, population growth, life expectancy, share aged 65+, exports and imports as % of
  GDP.

A series that a source does not publish for a country stays in the tree. Its row is empty and says why (the OECD sends
404, which is cached as "no data of this series for the country").

## 3. The table

### Frequency and periods

- Each row is shown at the coarser of its own frequency and the table's. Daily and weekly series always aggregate.
- Aggregation is the **period average**:
  - Monthly to quarterly or annual, and quarterly to annual, need every sub-period. An incomplete quarter or year
    stays empty. Exception: a period that is over and short of exactly one sub-period while the series has data
    before and after it (a month the source never published, e.g. the US BLS October 2025 releases lost to the
    shutdown) is averaged over the sub-periods that exist and flagged `gap`. A period short only because of
    publication lag (nothing published after it yet) or because the series starts inside it stays empty.
  - Daily and weekly averages of the running period are shown with the flag `partial`.
- A quarterly or annual row in a monthly table sits in the last month of its period (Q2 in June, a year in December).
  In a quarterly table, an annual row sits in Q4.
- University of Michigan rows at `Q` and `A` use the survey's own quarterly and yearly tables, not averages of months.
- The default `to` is the latest period with data in any row. Running-period averages are left out. Projections are
  left out too, except in annual tables, where the IMF WEO projections count up to the current year + 2.
- At most 360 columns. A longer range is cut and a note says so.
- Fetch window: from (the first column's year − 1), rounded down to a multiple of 5. Caches are shared across nearby
  ranges, and `yoy` always has its base.

### Transformations

`mom`, `yoy`, `diff` and `ann` compare a period with the previous one (`yoy`: the same period a year earlier) at the
row's own shown frequency.

| `chg` | `mom` / `yoy` | `diff` | `ann` |
|---|---|---|---|
| `pct` | % change (unit "%") | difference (unit "Δ <unit>") | ((v / prev)^(periods per year) − 1) × 100 |
| `pp` | difference (unit "pp" when the unit is a %, else "Δ <unit>") | difference | empty |

A % change from a base ≤ 0 is empty. Example: in the reference table, PAGO_R moves from 74 to 71, which is −3 pp, not
−4.1 %.

### Marks

- `magnitude_flag`: the row's unit differs from the first series row of the table. The UI shows "*". In the Consumer
  Confidence table, ICS, ICC and ICE (Index Q1 1966=100) have no mark; every "% Bal", "Mean, %" and "Median" row has
  one.
- `flags[i]`:
  - `proj`: IMF WEO projection. Years from the current one onward count as projections, the same rule as ECON.
  - `prelim`: UMich month still preliminary. This is a calendar rule: the month is the current one and the 4th Friday
    has not come (preliminary on the 2nd Friday, final two weeks later). The files do not carry the flag.
  - `partial`: running-period average.
  - `gap`: average of an ended period with one sub-period the source never published (see Frequency and periods).
- `notes`:
  - attribution for each source used
  - UMich embargo and licence
  - "frequency converted with the period average" when any row aggregates
  - placement of quarterly and annual rows
  - "rates, balances and diffusion indexes: changes as differences" when it applies
  - the node's own note
  - each unavailable section with its reason

## 4. University of Michigan (`sources/umich.py`)

| Tool | URL | What | When |
|---|---|---|---|
| Main-site files | `https://www.sca.isr.umich.edu/files/tbmics.csv`, `tbmiccice.csv`, `tbmpx1px5.csv` | ICS since 1952, ICC/ICE, median expected inflation 1y/5y | change at each release; carry the current month |
| Data archive | POST `https://data.sca.isr.umich.edu/data-archive/mine.php` (`table=all`, `qorm=M|Q|Y`, `year`, `format=CSV`) | the 358 all-respondent series (relative scores, means, medians, percentiles, every answer share, the memo sentiment groups), monthly from 1978, quarterly, yearly | 4 weeks after the month's final release (one month behind the files) |
| Subsets | POST `https://data.sca.isr.umich.edu/subset/output.php` (groups, variables, `scores=all`) | the main statistic of each variable by region, age, income, gender, education (monthly; quarterly adds age 35-44 … 65+, income quartiles and graduate studies; yearly adds income quintiles) | same embargo |

Rules:

- **Ticker grammar:** `UMICH:<STAT>[_<GROUP>]`.
  - `UMICH:ICS`, `UMICH:PAGO_R` (relative score), `UMICH:PINC2_MEAN`, `UMICH:PX1_MED`.
  - `UMICH:PAGO_F` is an answer share (component), not the female group of PAGO.
  - `UMICH:ICS_F` is the sentiment of women. `UMICH:PAGO_R_A1834` is a band.
  - `UMICH:ICS_INC31` is a memo column of the archive.
- **Column mapping, checked against the published tables:**
  - The main statistic of each variable is `<var>_r` for the % Bal scores and `<var>_mean` for the probabilities.
    Medians are `px1_med`, `px5_med`, `inex_med`, `inv_md`, `hmv_md`, `gas1px_md`, `hompx1_md`.
  - `*_r50` is the interquartile range, not a median.
  - The files' `PX_MD` and `PX5_MD` are `px1_med_all` and `px5_med_all` (4.7 and 3.5 in October 2026, the same in
    both tools).
- **Merge:** monthly All Respondents rows use the archive, and the five headline columns are extended with the current
  month from the main files.
  - So in early December 2026: ICS, ICC, ICE and expected inflation run to November 2026 (51.5 / 49.4 / 52.9 / 4.5 /
    3.4), and every other variable runs to October 2026.
  - A note says so. The breakdown tabs end in October 2026.
- **Not read:**
  - Political party identification exists only as a binary .xls (table 5b) behind a signed link. The node is shown
    `unavailable` with that reason.
  - The University's "rel" score family has no medians for `inv`, `hmv` and `hompx*`, so subsets are requested with
    `scores=all` and filtered to the main statistics.
- **Licence** (https://data.sca.isr.umich.edu/agreement.php): internal, non-commercial use with the attribution
  "Surveys of Consumers, University of Michigan", no redistribution.
  - This single-user terminal shows the data and keeps a 12 h cache in its own SQLite. It never re-publishes.
  - The table's `notes` carry the attribution and the licence line.
- The gasoline price expectation medians are published in cents. Values such as 0.2 are the University's own
  interpolated medians when most answers are "no change".

## 5. Fetching and caching

| Source | How | Concurrency | Cache |
|---|---|---|---|
| FRED | `fred.public_many(ids, start)` in chunks of 12 ids, keyless graph CSV, no browser user agent | 2 chunks at a time | kv `fred:many:<chunk>:<start>` 6 h (existing) |
| University of Michigan | archive or subset POST, plus the three main files | one job per table | kv `wes:umich:v1:all:<freq>:<start>`, `wes:umich:v1:sub:<tab>:<freq>:<start>` 12 h; files in the raw cache 12 h |
| BCB SGS | `bcb.series(code, years)`: date-range form, 10-year windows, incremental refresh | 2 at a time | `macro_obs` + kv `sgs:` 6 h (existing) |
| Ipeadata | `ecst.ipea_series` over **https** | 2 at a time | `macro_obs` + kv `ipea:` 12 h (existing) |
| OECD | one SDMX query per flow and country covering every OECD series of the country's tree (values joined with `+`), `format=jsondata` | sequential; `net.MIN_INTERVAL` 3 s | kv `wes:oecd:v2:<flow>:<key>:<start>` 12 h; a 404 is cached as "no data" |
| IMF WEO | `ecst.imf_series` (DataMapper, one file per indicator) | 2 at a time | raw cache 7 d (existing) |
| World Bank | `worldbank.series` | 2 at a time | kv `wb:` 7 d (existing) |

- The OECD's SDMX-JSON repeats the same series key once per chunk of observations: the `"0:0:2:…"` key appeared 4
  times in one answer. A plain `json.loads` keeps only the last chunk, which gave 7–14 scattered observations instead
  of 82. `wes.load_sdmx_json` merges the repeated keys.
  - The same message parsed by `sources/sdmx.py` (SERIES `OECD:`) still has the problem. See §8.
- The OECD allows about 20 queries a minute and 60 an hour per IP. After a 429 the table stops querying the other
  flows of that country and marks their rows with the limit message.
- Pool threads run with `admission.carry`. The store connection is opened before the pool.
- Fixtures mode (`PERSONALBB_MODE=fixtures`) never touches the network. Each row gets a deterministic random walk
  seeded by its key, and the answer has `fixture: true`.

## 6. ASK exposure (to be wired by the lead)

All five routes serve public data and no user input beyond the query, so they are `public`. The kv namespace `wes`
holds only public caches (OECD groups, UMich tables) and is `public`. `test_wes.ContractTest.test_ai_exposure_public`
checks this once the wiring exists. Until then it is skipped.

## 7. Live check (2026-12-03, sandbox)

- **US tree:** 381 nodes, 334 leaves, 18 categories, sources fred/umich/oecd/imf.
- **US › Surveys › Consumer Confidence, All Respondents, Mar–Apr 2025** (`from=2025-03&to=2025-04`). The values
  reproduce the reference screen (Apr / Mar):

  | Series | Apr / Mar |
  |---|---|
  | ICS | 52.2 / 57.0 |
  | ICC | 59.8 / 63.8 |
  | ICE | 47.3 / 52.6 |
  | PAGO | 71 / 74 |
  | PEXP | 78 / 86 |
  | PTRD | 71 / 76 |
  | PAGO5 | 98 / 100 |
  | PEXP5 | 100 / 103 |
  | PTRD5 | 100 / 101 |
  | INEX | 128 / 130 |
  | RINC | 46 / 49 |
  | PINC2 | 37.3 / 36.5 |
  | PINC | 23.9 / 25.0 |
  | PJOB | 21.1 / 23.1 |

  The "*" marks fall on the same rows as the reference. Memo: income bottom third 49.5 / 51.5, age 18-34 48.4 / 57.7.
  Party identification is unavailable with its reason.
- **By Age** (latest, to 2026-10). ICS 48.0, with 18-34 40.7, 35-54 47.8, 55+ 51.0. PAGO_R 62, with 63 / 64 / 61.
  The quarterly-only bands are dropped from the monthly table.
- **Other breakdowns:**
  - By Income yearly: 2025 ICS 57.6, bottom 20% 51.9 … top 20% 63.1.
  - By Education quarterly: Q3 2026 ICS 51.7, graduate studies 51.3.
  - By Region for PX1_MED: Oct 2026 4.7, West 4.7, North Central 4.9, Northeast 4.7, South 4.2.
- **FRED Labor Market, `tr=yoy`** (2025-12 → 2026-11):

  | Series | Values |
  |---|---|
  | PAYEMS | Oct +0.559 % |
  | UNRATE | Sep −0.2 pp. October has no value: there is no October 2025 base, because of the shutdown gap in the household survey |
  | Average hourly earnings | Oct +3.12 % |
  | ICSA | Nov −11.1 % (weekly averaged) |
  | JOLTS openings | Oct +7.9 % |
  | ECI | +3.37 % (Q3, at September) |

- **BR tree:** 165 nodes, 142 leaves.
  - BR › Prices (Dec 2025 → Nov 2026): IPCA Oct 0.14 % m/m, 12-month 4.63 %, IPCA-15 Nov 0.22, IGP-M Nov 1.24, cores
    MS 0.27 / EX0 0.10 / DP 0.19.
  - BR › Surveys: Fecomercio consumer confidence Oct 118.59, ICEI Nov 40.2, FGV construction confidence Nov 85.8.
  - Every BR category answered; the one empty row is the discontinued EMBI+ (last 2024-07, noted).
- **OECD:** after the repeated-key fix the US CLI query returns 82 monthly observations per series to 2026-10
  (CCICP 95.998, BCICP 100.481, LI 100.957), the same as the OECD CSV.
  - US › Surveys › Economic Sentiment (Dec 2025 → Nov 2026, no errors): OECD consumer confidence Oct 95.998 / Sep
    96.173 / Aug 96.357, business confidence Oct 100.481 / Sep 100.403 / Aug 100.371; Nov is empty (not published
    yet), economic policy uncertainty Nov 185.914.
  - BR › Surveys, OECD leading group: CLI Oct 102.428, consumer confidence Oct 99.542, business confidence Oct 98.853.
  - DE (generic tree) › Key Indicators, quarterly (2024-Q4 → 2026-Q3, no errors): Q3 2026 CLI 100.871, real GDP
    +0.122 % q/q, CPI 2.969 % y/y, core 2.539 % y/y, unemployment 4.033 %, 10-year yield 3.243 %. The IMF annual
    growth (0.2 % for 2025) sits in the Q4 2025 column.
  - DE › Prices, monthly (Nov 2025 → Oct 2026): CPI Oct 2.846 % y/y, core 2.274 % y/y, CPI index 133.367.
  - The first runs hit the shared OECD quota (429). Those rows came back empty with the bilingual "query limit"
    message and the other sources still filled the table.

Saved real outputs are in the session scratchpad, `econ/api/wes/*.json`.

## 8. Known gaps

- Political party identification (UMich table 5b) is not read: it is a binary .xls behind a signed link.
- The UMich archive and subsets run one month behind the headline files (embargo). Only the five headline columns
  carry the current month.
- Not read, because there is no free machine-readable source: Conference Board, ICSC, Johnson Redbook, NAHB, the
  Richmond and Kansas City manufacturing surveys (spreadsheets only), and the FGV IBRE confidence indexes.
- `sources/sdmx.py` (used by SERIES `OECD:`) parses the OECD's SDMX-JSON with a plain `json.loads`, so it keeps only
  the last chunk of each repeated series key and returns sparse series. The fix is the same object hook as
  `wes.load_sdmx_json`, or `format=csv`. That module belongs to another owner.
- The OECD quota (about 60 queries an hour, shared by every function on the PC) can leave OECD rows empty for a
  while with a "query limit" message. The 12 h cache makes this rare after the first load.
