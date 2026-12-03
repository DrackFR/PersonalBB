# ECFC: economic forecasts, API and method

ECFC is the Economic Forecasts function. For one country (or the euro area, or the world) it shows a grid of
indicators by year or by quarter. Each cell holds the actual value, or the forecasts of official and private
contributors with their composite (median). The screen also shows a probability of recession. The worker side lives in
`sidecar/src/personalbb_worker/ecfc.py`, with five new source modules.

All sources are public and keyless. Every answer names its sources in `source` ("Calculado pelo PersonalBB com dados
de … / Computed by PersonalBB using data from …"). Models and derived values are labelled as such, and a missing value
is `null` with a reason, never zero.

| Module | Role |
|---|---|
| `ecfc.py` | the three routes, the providers (one per contributor), definitions, composite, actual/forecast rule, recession, forecast evolution |
| `sources/spf_philly.py` | Philadelphia Fed: Survey of Professional Forecasters (`medianlevel.xlsx`, `mediangrowth.xlsx`, `prob.xlsx`) and Livingston Survey (`medians.xlsx`) |
| `sources/ecb_spf.py` | ECB Data Portal: ECB SPF (point forecasts and probability bins) and Eurosystem/ECB staff projections (MPD) |
| `sources/oecd_eo.py` | OECD Economic Outlook (`DSD_EO@DF_EO`), one batched query per area, plus coverage |
| `sources/ameco.py` | European Commission AMECO bulk file (`ameco0.zip`) |
| `sources/recession.py` | NY Fed yield-curve model (`allmonth.xls`), the probit formula, and the Polymarket / Kalshi lookups |
| reused, unchanged | `sources/imfweo.py` (IMF DataMapper), `sources/fred.py` (`public_many`, `meta_many`), `sources/bcb.py` (SGS), `sources/bcb_olinda.py` (Focus), `sources/polymarket_gamma.py`, `sources/kalshi.py`, `dsetgeo.py`, `ecst.countries()` |

## 1. Routes

### `GET /api/econ/ecfc`

| Parameter | Values | Default |
|---|---|---|
| `country` | ISO-3, ISO-2 or a name (`JPN`, `JP`, `Japan`); `EMU` for the euro area (aliases `EA`, `EZ`, `EURO`, `EA20`, `U2`, `EUR`, "euro area"); `WLD` for the world | `USA` |
| `contributor` | `composite` or one id: `imf`, `oecd`, `ec`, `ecb`, `fed`, `spf`, `liv`, `ecbspf`, `focus`, `top5` | `composite` |
| `freq` | `A` (years) or `Q` (quarters) | `A` |
| `kind` | `all`, `private`, `official`: restricts the composite to that kind of contributor | `all` |

The answer:

```
{
  country: {iso3, iso2, name: [pt, en]},
  freq, kind, contributor,
  contributors: [{id, name, kind, edition, as_of, url, has_quarterly, stale, ingested_at}  // those that answered
                 | {id, name, kind, edition: null, as_of: null, url, has_quarterly: false, error}],  // those that failed
  columns: [{key: "2026" | "2026Q4", label: "2026" | "Q4 26", kind: "actual" | "estimate" | "forecast"}],
  sections: [{id, label: [pt, en], rows: [row]}],
  omitted_rows: [{id, label, parent, why: [pt, en]}],      // rows no source covers for this country
  recession: {value, unit, kind, horizon, source, url, as_of, definition: [pt, en], alternatives: [...]} | {value: null, why},
  notes: [[pt, en]], sources: {id: {name, url, as_of, edition, ingested_at, stale}},
  source, errors: {id: message}, ingested_at, stale, as_of
}
row  = {id, label: [pt, en], unit, digits, parent, expandable, definition: [pt, en], basis, series, cells: [cell]}
cell = {value, kind: "actual" | "estimate" | "forecast", n, min, max, contributors: {id: value},
        excluded?: {id: {value, why}}, notes?: [[pt, en]], source?: id (actual cells), why?: [pt, en] (value null)}
```

- `row.series` is the id of the series behind the actual values (`FRED:GDPC1`, `SGS:22099`,
  `OECD:EO.JPN.CPI_YTYPCT.A`, `IMF:NGDP_RPCH.JPN`…), for the "chart this series" actions.
- `excluded[id].why` is `basis:<code>` (another definition, see §3) or a flag code: `pce`, `technical`, `dbgg`.
- `notes` list the labels of the values that went into the cell: derived, fiscal year, another public-sector concept,
  market-based assumption, and so on.
- In actual cells `n`, `min` and `max` are null and `contributors` is empty: `source` names where the value came from.
- With `contributor=<id>` the grid shows that contributor alone. Its values keep their own definition, with a note when
  it differs from the row's. The answer is HTTP 400 (`LookupError`) when that contributor does not cover the country. When its source failed instead
  (e.g. HTTP 429), the answer is the source error (HTTP 502), not "no coverage".
- Rows: a main row is in `sections` when at least one cell has a value; otherwise it moves to `omitted_rows`. A child
  row (`parent` set) behaves the same, and `expandable` is true on a parent that kept at least one child.
- Values are rounded to 4 decimals; the UI formats them with `digits`. A value such as -0.008 shown with one decimal
  should read "0.0", not "-0.0".
- In fixtures mode (`PERSONALBB_MODE=fixtures`) the route answers a small synthetic grid with `fixture: true` and
  `source: "FIXTURE (sintético)"`.

### `GET /api/econ/ecfc/countries`

The country picker. `countries: [{iso3, iso2, name: [pt, en], contributors: [ids], official: n, private: n,
quarterly: bool, has_flag: bool, group: bool}]`. Groups (`EMU`, `WLD`) come first, then the countries by English name.

- The list is the union of IMF WEO, the OECD Economic Outlook coverage and AMECO, plus the national surveys: USA gets
  fed, spf and liv; EMU gets ecb and ecbspf; BRA gets focus and top5.
- IMF regional aggregates, which have no ISO code, are left out.
- `has_flag` means `iso2` exists, so the UI can draw the flag from it (`EU` for the euro area).
- `contributors: {id: {name, kind, url}}` describes every contributor.

### `GET /api/econ/ecfc/history`

Parameters: `country`, `row` (any row id of §2), plus `contributor`, `freq` and `kind` as above. This route backs the
"96) Chart" action. It returns:

- `actual: [{date: "2024" | "2024Q3", value, source}]`: the actual cells built by the same rule as the grid.
- `forecasts: [{id, name, kind, target: "2027", points: [{date, value}]}]`: how each contributor's forecast for a target
  year moved over time. Targets are last year to three years ahead.
- `left_out: {id: reason code}`: contributors whose path is on a definition the grid keeps out of the composite, so the
  chart leaves them out too (the same rule as the grid: SPF CPI and core CPI are Q4/Q4, Focus and Top 5 unemployment
  is the Q4 rate, Focus debt is the BCB concept). Each one also gets a line in `notes` ("… left out of the chart: …").
  This applies to the composite only: with `contributor=<id>` the chart keeps that contributor's own path, as the grid
  keeps its own value, and `notes` gets a definition line instead ("Philadelphia Fed SPF (median): another definition:
  Q4 over Q4"). When no evolution path is left, the UI shows these notes under the "Actual & forecasts" chart.

The points come from two places:

- **Sources that publish their past forecasts:**
  - ECB SPF: every round since five years ago.
  - Philadelphia Fed SPF: every round since 2005. GDP, IP and consumption are year-over-year growth from the round's
    own levels, so the first year of each round is left out.
  - Livingston: every survey.
  - ECB staff projections: every exercise since five years ago.
  - BCB Focus and Focus Top 5: daily medians, one point a week, from three years before the target.
- **The editions this app has seen** of the IMF, OECD, EC and Fed SEP, which publish only their latest edition. The
  first time an edition is seen for a country, its annual values that match the rows' definitions are kept in kv
  `ecfc:vint:<id>:<iso3>:<edition>`. These lines therefore start with the app's first use.

In quarterly mode the route returns the actual history only.

## 2. Rows

Rows are grouped in sections, as on the reference screen:

| Section | Row id | Label (en) | Unit | Annual definition | Quarterly definition |
|---|---|---|---|---|---|
| Economic Activity | `gdp` | Real GDP (YoY%) | % | annual average growth | country convention: SAAR q/q (USA, JPN, CAN), q/q (euro members, GBR, AUS, NZL, KOR, CHE, Nordics, CEE, MEX), else y/y (BRA, CHN, IND…); the label changes to match |
| | `gdp_cons`, `gdp_gov`, `gdp_inv`, `gdp_exp`, `gdp_imp` (children of `gdp`) | Private / Government Consumption, Fixed Investment, Exports, Imports (YoY%) | % | annual average growth | — (annual only) |
| | `gdp_agri`, `gdp_ind`, `gdp_serv` (children of `gdp`) | GDP: Agriculture / Industry / Services (YoY%) | % | annual average growth (BCB Focus only) | — |
| | `ip` | Industrial Production (YoY%) | % | annual average growth | SAAR q/q |
| | `housing` | Housing Starts (Mil, annualized) | millions | annual average | quarter average |
| Price Indices | `cpi` | CPI (YoY%) | % | annual average; **Dec/Dec for Brazil** (IPCA convention) | y/y |
| | `core` (child of `cpi`) | Core CPI (YoY%) | % | annual average | y/y |
| Labor Market | `unemp` | Unemployment (%) | % | annual average | quarter average |
| External Balance | `ca` | Curr. Acct. (% of GDP) | % of GDP | annual value | quarterly value |
| Fiscal Balance | `budget` | Budget Balance (% of GDP) | % of GDP | annual value (general government net lending) | quarterly value |
| | `debt` | Gov. Debt (% of GDP) | % of GDP | annual value (general government gross debt) | quarterly value |
| Interest Rates | `policy` | Policy Rate (%) | % | end of year (a Q4 average is accepted as its proxy, and labelled) | quarter average |
| | `r3m` | 3M Rate (%) | % | annual average | quarter average |
| | `y10` | 10Y Yield (%) | % | annual average | quarter average |
| Currency | `fx` | FX vs USD (label "Currency: USDJPY", "EURUSD"…) | market quote | end of year | end of quarter |

FX follows the market quote: EUR, GBP, AUD and NZD in US dollars per unit, every other currency in units per US dollar.
There is no FX row for the United States, and none for the world.

## 3. Contributors and definitions

| Id | Contributor | Kind | Countries | What it gives | Definitions and flags |
|---|---|---|---|---|---|
| `imf` | IMF World Economic Outlook (DataMapper; edition from `/indicators`, e.g. October 2026) | official | ~190 | GDP (`NGDP_RPCH`), CPI average (`PCPIPCH`) and end of period (`PCPIEPCH`, used for Dec/Dec), unemployment (`LUR`), current account (`BCA_NGDPD`), budget (`GGXCNL_NGDP`), debt (`GGXWDG_NGDP`); to +5 years | India: fiscal year (`fy`, kept, labelled) |
| `oecd` | OECD Economic Outlook (number and version from the dataflow; 119 = June 2026) | official | 58 areas incl. EA17, BRA, CHN, IND, W | GDP and components, CPI (or HICP), core, unemployment, current account, net lending, gross financial liabilities, policy / short / long rates, exchange rate; annual to +1 year, quarterly to Q4 of +1 year | policy: Q4 average as the year-end proxy; debt = gross financial liabilities (`gfl`, kept, labelled); exchange rate = **technical assumption** (`technical`, excluded from the composite); India `fy` |
| `ec` | European Commission AMECO (spring / autumn forecast, from the zip's build date) | official | EU, euro area (EA21, else EA20), USA, JPN, GBR, CAN, CHE, NOR, KOR, MEX, AUS, NZL, TUR… | growth of real GDP and components from levels; HICP for EU members and the euro area, national CPI otherwise; unemployment, current account, net lending, gross debt; to +2 years | — |
| `ecb` | Eurosystem / ECB staff projections (latest MPD exercise, e.g. S26 = September 2026) | official | euro area | GDP and components, HICP, HICP ex food and energy, unemployment, current account, budget balance, debt, 3M and 10Y rates; quarterly GDP (q/q), HICP, core, unemployment, rates | core is HICP ex energy and food (`hicp_xfe`, labelled); rates are market-based assumptions (`mkt`, labelled) |
| `fed` | Federal Reserve SEP medians (FRED `GDPC1MD`, `UNRATEMD`, `PCECTPIMD`, `JCXFEMD`, `FEDTARMD`) | official | USA | GDP Q4/Q4, unemployment Q4 average, PCE and core PCE inflation Q4/Q4, fed funds end of year | GDP and unemployment: another definition (excluded from the annual-average composite, listed in `excluded`); PCE in the CPI rows: another measure (`pce`, excluded); only the fed funds path enters the composite |
| `spf` | Philadelphia Fed SPF, latest round (median) | private | USA | GDP, consumption, IP growth; housing starts; CPI and core CPI; unemployment; T-bill; 10Y; quarters (survey quarter + 4) and years (survey year + 3) | annual growth from the survey's levels. The survey year uses FRED's actual average of the year before, put back in the survey's data vintage (times the survey's known quarter over today's FRED level for it, so a revision published after the survey cancels out), and only when those two levels agree within 1% (same base year), else it is left out; it is flagged `derived`. CPI / core annual = Q4/Q4 (excluded from the annual-average composite); quarterly CPI y/y is chained from FRED CPI levels and the survey's annualised q/q (`derived`) |
| `liv` | Livingston Survey, latest (median) | private | USA | GDP, CPI and IP growth (annual averages), housing starts, unemployment | — |
| `ecbspf` | ECB Survey of Professional Forecasters, latest round (mean: the ECB publishes only the average) | private | euro area | GDP, HICP, core HICP, unemployment, calendar years | core = HICP ex energy and food |
| `focus` | BCB Focus, latest survey (median) | private | Brazil | GDP and components (demand and supply side), IPCA (Dec/Dec), unemployment, nominal balance, gross debt, Selic (end of year), BRL (end of year), current account (US$ bn ÷ IMF nominal GDP in US$, `derived`); quarterly GDP y/y, unemployment, BRL, IPCA (quarterly change chained into a 12-month rate, `derived`) | unemployment = Q4 value (another definition; excluded from the annual-average composite); nominal balance = consolidated public sector (`psc`, kept, labelled); gross debt = BCB concept, ~13 pp below the IMF's (`dbgg`, excluded) |
| `top5` | BCB Focus Top 5 (median of the five best forecasters) | private | Brazil | GDP, IPCA, unemployment, Selic, BRL | the medium-term ranking where published, else the short-term one (Selic), else the long-term one |

**Composite.** The composite of a cell is the median of the contributors whose value has the row's definition. A
compatible definition also counts, labelled: a Q4 average stands for a year-end level. `n` is the number of values
used; `min` and `max` span them. `kind=private|official` restricts the median to that kind of contributor.

Two kinds of value stay out of the median and are listed in `excluded` with the reason:
- a value with another definition (`basis:q4q4`, `basis:q4`, `basis:avg` when the row is Dec/Dec…);
- a value flagged `pce`, `technical` or `dbgg`.

Definition codes (`basis`):

| Code | Meaning |
|---|---|
| `avg` | annual average |
| `q4q4` | Q4 over Q4 |
| `decdec` | December over December |
| `q4` | Q4 average |
| `eop` | end of period |
| `ann` | annual value |
| `yoy` | over the same quarter a year earlier |
| `qoq` | over the previous quarter |
| `saar` | over the previous quarter, annualised |
| `qavg` | quarter average |
| `q` | quarterly value |

## 4. Actual, estimate, forecast

- **Columns.**
  - Years: current year −8 to current year +1, then +2 and +3 while some contributor in the grid has GDP, CPI,
    unemployment, IP, housing or policy values for them.
  - Quarters: the four quarters before the current one, then the current quarter and the next five; the sixth and
    seventh quarters ahead are added while some contributor has GDP, CPI or unemployment values for them.
  - The column's `kind` follows the GDP row's rule below.
- **A cell is actual** when two conditions hold:
  - its period ended at least the row's publication lag ago. Annual lags: GDP and components 75 days, IP 45, housing
    30, CPI 20, unemployment 45, current account 100, budget and debt 120, rates and FX 1. Quarterly lags: GDP 45, IP,
    housing and CPI 20, unemployment 40, current account 90, fiscal 100, rates and FX 1.
  - a source of actuals has the value. The sources are tried in this order:
    1. national data;
    2. the official datasets, but only for periods whose period end + lag falls on or before the dataset's edition
       date (OECD June 2026 counts as actual for 2025, not for 2026);
    3. the order is OECD, EC, ECB, then IMF. The IMF comes last because DataMapper rounds to one decimal. For the euro
       area the order is ECB, EC, IMF, OECD, because the OECD's EA17 is not the current composition.

  Technical and market assumptions never count as actual.
- **National data used for actuals:**
  - United States, FRED: `GDPC1`, `PCECC96`, `INDPRO`, `HOUST`, `CPIAUCSL`, `CPILFESL`, `UNRATE`, `DFEDTARU`,
    `TB3MS`, `GS10`.
  - Brazil, BCB SGS:
    - 22099: GDP volume index, not seasonally adjusted.
    - 24369: PNAD Contínua unemployment. The rolling quarters ending in March, June, September and December are the
      calendar quarters, and the annual figure is their average.
    - 433: IPCA. The quarterly figure is the 12-month change to the quarter's last month; the annual figure is Dec/Dec.
    - 432: Selic target.
  - Exchange rates: FRED H.10 monthly averages, taking December (or the quarter's last month).
  - Every other country with an ISO-2 code: OECD MEI on FRED, `IRLTLT01ccM156N` (10Y) and `IR3TIB01ccM156N` (3M),
    `EZ` for the euro area.
  - A year is complete only with all its months (or quarters). For example, FRED's 2025 CPI lacks October 2025, so the
    2025 US CPI comes from the OECD.
- **Estimate:** the period is over, but no source of actuals has a value yet. The cell shows the composite of the
  forecasts (for example Q3 2026 GDP of Japan in December 2026).
- **Forecast:** everything else.
- An actual cell that no source has stays `kind: "actual"` with `value: null` and a `why`.

## 5. Probability of recession

| Country | Source | Definition and horizon |
|---|---|---|
| USA | NY Fed yield-curve model (`allmonth.xls`, latest `Rec_prob`) | probit on the 10y–3m Treasury spread, `P = Φ(-0.5333 - 0.6330 × spread)`: probability of a US recession twelve months ahead. Horizon = target month; `as_of` = month of the spread. Alternatives: SPF `RECESS5` (mean probability of negative real GDP growth four quarters after the survey quarter) and a Polymarket market when open |
| Euro area | ECB SPF probability bins for real GDP growth next year | sum of the bins wholly below zero (`TN…`, `FN…TN…`): mean probability that euro-area growth next year is negative |
| Others | 1) Polymarket (search "recession"), else Kalshi `KXWRECSS` (country markets); 2) else a **model**: the same probit on the country's 10y–3m spread (OECD MEI on FRED) with the US coefficients, labelled "not estimated for this country"; when the last month both rates have is over 180 days old (some MEI copies on FRED stopped years ago, e.g. Russia's 10y in 2018-06), `value: null` with `as_of` = that month and a `why`; 3) else `value: null` with `why` | market price = implied probability; `horizon` = the year in the question (e.g. "2026"), `close` = market close |

Checked live on 2026-12-03: USA 12.42% (October 2027; SPF RECESS5 21.8%), euro area 4.05% (2027), Japan 11.5%
(Polymarket, "Japan recession in 2026?"), China 2.55% and India 0.7% (Kalshi, 2026), Germany 15.2% (model, spread
0.78), United Kingdom 3.95% (Polymarket), Brazil null (no market and no 10y/3m series on FRED).

## 6. Caching and limits

kv namespace `ecfc` (public data; classify it PUBLIC in `ai_exposure.KV`):

| Key | Content | TTL |
|---|---|---|
| `ecfc:spf:level:v1`, `ecfc:spf:growth:v1`, `ecfc:spf:prob:v1`, `ecfc:liv:v1` | Philadelphia Fed workbooks, parsed | 1 day |
| `ecfc:ecbspf:points:v1`, `ecfc:ecbspf:bins:v1:<topic>:<year>`, `ecfc:mpd:v1` | ECB SPF and staff projections | 12 h |
| `ecfc:eo:cov:v1` / `ecfc:eo:v1:<area>` | OECD EO coverage / one area (all measures, A+Q) | 7 days / 1 day |
| `ecfc:ameco:v1` (+ raw `ameco0.zip` in `DATA_DIR/raw`) | AMECO, parsed (0.3 s; the 7.4 MB download is the slow part of a first load) | 7 days |
| `ecfc:rec:nyfed:v1` | NY Fed model rows | 1 day |
| `ecfc:focus:<entity>`, `ecfc:focushist:<a|t5>:<indicator>:<year>` | Focus latest survey / weekly history | 6 h (400 days for targets over 60 days ago) |
| `ecfc:vint:<id>:<iso3>:<edition>` | editions of IMF / OECD / EC / Fed seen by the app (not a cache: kept) | — |

Other caches it reuses: `dset:weo:v1:<indicator>` (the IMF caches each indicator for every country, 7 days),
`fred:many:…`, and the SGS store.

There is no cache of the composed grid: providers run in parallel (6 threads, `admission.carry`), and a provider
that fails goes into `errors` and `contributors[].error` without stopping the grid.

The OECD allows about 20 queries a minute and 60 an hour per IP. ECFC makes one query per area a day plus a coverage
query a week, paced 3 s apart under the shared `"OECD"` source. During development, a burst of tests used up the hourly
quota, and the grid then answered without the OECD (listed in `errors`).

## 7. Live check (2026-12-03, sandbox)

Editions found:

| Source | Edition |
|---|---|
| IMF | October 2026 |
| OECD | EO 119 (June 2026, v1.5) |
| AMECO | Autumn 2026 (built 2026-11-27) |
| ECB staff projections | S26 (2026-09-10) |
| ECB SPF | 2026 Q4 |
| Philadelphia Fed SPF | 2026 Q4 |
| Livingston | June 2026 |
| Focus | 2026-11-27 |
| Fed SEP | September 2026 |

Grids printed for USA, JPN, BRA, EMU, DEU, CHN, IND and GBR (annual), and USA, EMU, BRA, JPN (quarterly). Japan
against the reference screen:

| Japan | 2018 | 2019 | 2020 | 2021 | 2022 | 2023 | 2024 |
|---|---|---|---|---|---|---|---|
| CPI, reference | 1.0 | 0.5 | 0.0 | -0.3 | 2.5 | 3.3 | |
| CPI, ECFC (OECD EO history) | 0.97 | 0.48 | -0.01 | -0.26 | 2.52 | 3.25 | 2.7 |
| Unemployment, reference | 2.4 | 2.4 | 2.8 | 2.8 | 2.6 | 2.6 | 2.5 |
| Unemployment, ECFC | 2.44 | 2.35 | 2.78 | 2.82 | 2.60 | 2.57 | 2.54 |

Rounded to one decimal, every value matches. The IMF's rounded figure for 2021 CPI is -0.2, which is why the OECD
comes first in the actual order.

## 8. Known gaps

- **Quarterly actuals outside the US and Brazil.** No national quarterly GDP, CPI or unemployment source is wired for
  other countries yet (OECD QNA / Eurostat would cost more OECD queries). Recent quarters then show the official
  datasets' values as estimates.
- **No free private forecasts for most countries.** Japan, Germany, China, India and the United Kingdom have official
  contributors only (IMF, OECD, EC). Consensus Economics, FocusEconomics and similar sources are paid.
- **Industrial production and housing starts** have contributors only for the US (SPF, Livingston). For other
  countries they move to `omitted_rows`.
- **The Fed SEP mostly stays out of the annual-average composite**, because its definitions are Q4/Q4 and PCE. It is
  visible with `contributor=fed` and in `excluded`.
- **China 3M rate.** The OECD's China "short-term rate" history is the frozen benchmark lending rate (4.35). It is
  shown as published.
- **Fixed lists.** Polymarket market names are matched with a fixed list of country patterns
  (`recession.NAMES`: "US", "U.S.", "United States", "America" but not "Latin / South / Central / North America";
  "UK", "U.K.", "Britain"…), and Kalshi tickers with a fixed list of country codes.
- **World Bank Global Economic Prospects** is not used (not verified as a keyless source).
