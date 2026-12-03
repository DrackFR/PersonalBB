# ECTR: trade API and method

ECTR is the Economics Trade function. It has five tabs: Latest, Historical flows, Concentration, Value Added – Flows
(Sankey) and Value Added – Sectors. Each tab is backed by one GET route in `sidecar/src/personalbb_worker/ectr.py`,
and a sixth route serves the reference lists. All data are public and keyless. Every answer is in **USD million**
(`"unit": "USD mn"`) unless it says otherwise. Every answer names its sources in `source` / `source_pt` ("Computed by
PersonalBB using data from …" / "Calculado pelo PersonalBB com dados de …").

| Module | Role |
|---|---|
| `ectr.py` | the six routes, the Sankey and sector builds, totals / partners / ranking / HHI logic, labels (en/pt) |
| `sources/oecd_tiva.py` | OECD SDMX: TiVA 2026 edition (IMGRVA, EXGRVA, MAINLV) on the `sti-public` host, plus DF_IMTS (monthly totals) and BIMTS HS2 (bilateral by chapter) on the public host |
| `sources/imf_imts.py` | IMF IMTS (ex-DOTS) by partner, SDMX 2.1 on `api.imf.org`: annual from 1948, monthly from 1971 |
| `sources/census_trade.py` | US Census `country.xlsx`: US goods trade by partner, monthly |
| `sources/comexstat.py` + `comexdest.py` (reused, not changed) | Brazil's Comex Stat by country, monthly |

## 1. Sources and their status (checked live 2026-12-03)

| Source | What ECTR takes from it | Access | Notes |
|---|---|---|---|
| OECD TiVA 2026 edition (`OECD.STI.PIE`, v1.2) | IMGRVA, EXGRVA, MAINLV (EXGR, EXGR_DVA, EXGR_FVA); 124 areas × 80 ISIC Rev.4 activities; 1995, 2000, 2005, 2010, 2015, 2020-2024 | keyless SDMX-CSV, **only** on `https://sdmx.oecd.org/sti-public/rest` (the public host has only stubs that answer HTTP 500) | **model**: OECD estimates from inter-country input-output tables, not customs data. Every TiVA answer says so in `notes` |
| OECD IMTS (`DF_IMTS`) | monthly goods exports and imports against the world, seasonally adjusted (`Y`) and not (`N`), 51 areas (USA, BRA, DEU… not VNM) | keyless, public host | totals and MoM of the Latest tab |
| OECD BIMTS HS2017 2-digit | balanced (mirror-reconciled) bilateral goods trade by HS chapter, 1995-2024 | keyless, public host | Concentration (partner and product) |
| IMF IMTS | exports FOB / imports CIF (FOB when CIF is not published) by partner, ~227 reporters | keyless SDMX 2.1 (`api.imf.org`), CSV | values in plain USD (converted to millions); latest month lags ~3 months (2026-07 on 2026-12-03) |
| US Census `country.xlsx` | US imports (general, customs) and exports (F.A.S.) by partner country and group, monthly, not seasonally adjusted | keyless public workbook (~1.9 MB; the Census data API now needs a key) | partners of the Latest tab for the US |
| Comex Stat (MDIC/SECEX) | Brazil exports / imports FOB by country, monthly | keyless (`api-comexstat.mdic.gov.br/general`) | partners of the Latest tab for Brazil |

OECD limits are about 20 queries a minute and 60 an hour per IP. Every OECD call is paced 3 s apart under the same
`"OECD"` source name as `sources/oecd.py`: one pacing, one breaker and one SOURCES switch for both modules. TiVA data
are cached 30 days and keyed by the dataflow version, so a new edition invalidates them by itself.

## 2. Common conventions

- **Background builds.** A first request can need several OECD calls (up to ~10 when they are paced 3 s apart).
  - Each route builds its answer in a thread and waits `WAIT` = 8 s. If the thread is not done, the route answers
    `{"status": "loading", "retry_ms": 1500, "since": s, "message": "carregando … / loading …"}` with HTTP 200, and
    the UI asks again after `retry_ms`. One build runs per parameter set.
  - A finished answer is served from memory for `KEEP` = 300 s.
  - A build that failed on a source re-raises the same error for `RETRY_AFTER` = 60 s, so a failing source is not
    hammered.
- **Errors.** A bad parameter, an unknown code, a year outside a dataset or a selection without data raises
  `ValueError` / `LookupError` → HTTP 400 `{"error": "pt … / en …"}`. A source failure raises `SourceError` → HTTP
  502 `{"error", "source", "status"}`.
- **Status fields.** Each answer has `status: "ok"`, `source`, `source_pt`, a source URL or list, `ingested_at` (the
  oldest cache entry used), `stale` (true when a cached copy was served because a refresh failed), `error` and
  `notes` (bilingual strings).
- **Missing data.** Missing values are `null` and never 0. TiVA cells missing from a cube are left out and counted in
  a note. Census months not yet published (written as 0 in the workbook) are dropped.
- **Countries.** Countries are given as ISO3, ISO2 or an English or Portuguese name (`dsetgeo`). TiVA routes also
  accept TiVA area codes (`EU27_2020`, `OECD`, `WXD`…, see `/meta`), plus `ALL` and `EU`.

## 3. `GET /api/econ/trade/meta`

No parameters. Returns the reference lists:

| Field | Content |
|---|---|
| `areas` | 124 TiVA areas `{code, label, label_pt, oecd_label, kind: economy\|rest\|aggregate, is_aggregate, groups: ["OECD"\|"WXOECD", "EU27_2020"?]}` |
| `industries` | the 80 TiVA activities `{code, label, label_pt, oecd_label, is_leaf, parent, group, broad, leaves}` (50 leaves; aggregates list their leaves) |
| `industry_choices` | `GOODS`, `ALL`, `SERVICES` with labels |
| `groups` | the 21 display groups of the Sankey (code, labels, leaves, `goods`) |
| `broad` | AGR, MIN, MAN, UTL, CON, SRV (broad sectors) |
| `columns` | the seven Sankey columns `va, vasec, vaind, exp, ind, expsec, imp` with labels |
| `countries` | 169 countries for the Latest, History and Concentration tabs (ISO3, labels) |
| `datasets` | years and units per dataset: TiVA version and years, BIMTS 1995-2024 and 97 HS chapters, IMF, OECD IMTS, Census, Comex Stat |
| `defaults` | `importer=USA, va=CHN, exporter=ALL, industry=GOODS, va_sector=ALL, top=5, year=<latest TiVA>, cols=[va, exp, ind, imp]` |

### Industry taxonomy

The 50 TiVA leaves sum exactly to `_T` (checked on the live cube). The aggregate → leaf sets in
`oecd_tiva.AGG` were checked against the cube; the codelist's own parent links are not reliable (for example,
`C241_2431` and `C16` point at `C`). The Sankey shows 21 display groups:

| Group | Leaves | Group | Leaves |
|---|---|---|---|
| AGRI Agriculture | A01-A03 | ELEC Electrical Equipment | C26, C27 |
| MINE Mining | B05-B09 | MACH Other Machinery | C28 |
| FOOD Food Products | C10T12 | TRAN Transport Equipment | C29, C301, C302T309 |
| TEXT Textile Products | C13T15 | OMAN Other Manufacturing | C31T33 |
| WOOD Wood & Paper | C16, C17_18 | UTIL Utilities | D, E |
| PETR Petroleum Products | C19 | CONS Construction | F |
| CHEM Chemicals & Pharma | C20, C21 | TRAD Trade | G |
| PLAS Rubber, Plastics & Minerals | C22, C23 | TRSP Transport & Storage | H49-H53 |
| METL Metals | C241_2431, C242_2432, C25 | INFO Information & Communication | J58T60, J61, J62_63 |
| FINA Finance & Real Estate | K, L | BUSI Business Services | M, N |
| OSVC Other Services | I, O-T | | |

`GOODS` = the 27 leaves of A, B and C. `SERVICES` = the 23 leaves from D to T.

## 4. `GET /api/econ/trade/va` — Value Added – Flows (Sankey)

| Param | Values | Default |
|---|---|---|
| `importer` | ISO3 / TiVA area / `ALL` (world imports, measured as EXGRVA gross exports to the world) | `USA` |
| `va` | value-added source area or `ALL` | `CHN` |
| `exporter` | `ALL` or one area | `ALL` |
| `industry` | `GOODS`, `SERVICES`, `ALL` or a TiVA ISIC code (leaf or aggregate, e.g. `C26`, `C`, `INFO`) — the exporting industry | `GOODS` |
| `va_sector` | `ALL` or an ISIC code: keep only value added created in that source industry | `ALL` |
| `top` | 1-15 nodes per column; the rest are grouped as Other | `5` |
| `year` | a TiVA year (`years_available`) | latest (2024) |
| `eu` | `1`/`0`: group the 27 EU members into one EU27 node; the chosen importer, value-added country and exporter always keep their own node (the EU27 node is then labelled "EU27 (other members)") | `1` |
| `cols` | ≥ 2 of `va, vasec, vaind, exp, ind, expsec, imp`, always shown in that order | `va,exp,ind,imp` |

`va=ALL` together with `exporter=ALL` is refused (400): one of the two must be fixed. `va_sector`, `vasec` and
`vaind` need one value-added country. With `va=ALL`, those columns are dropped and a note explains why.

**Response:**

- `title` / `title_pt`, `year`, `years_available`, `unit`, `total`, `top`, `other_rule`.
- `columns` [{key, label, label_pt}].
- `nodes` [{id `"col:code"`, col, code, label, label_pt, value, share (% of total), rank in its column, other
  (true for Other / Unallocated), members (for EU27), rest (true for "EU27 (other members)": no TiVA code stands for
  it, since `EU27_2020` includes the kept member, so the UI leaves it unclickable), leaves (for an `ind` or `vaind`
  display group: the UI maps them to one TiVA code to filter by, or leaves the node unclickable when no single code
  covers them)}].
- `links` [{source, target, value}]: one entry per pair of adjacent columns, sorted by value.
- `params` (normalised), `edition` {version, name}, `notes`, `source`, `source_url`, `ingested_at`, `stale`.

Value is conserved: every column sums to `total`.

### Method

- **Measures.**
  - `IMGRVA(i, c, e, k)` is the value added from source area *c* embedded in importer *i*'s gross imports from
    exporter *e* of the products of industry *k*.
  - `EXGRVA(c, s, e, k)` is the same quantity embedded in *e*'s gross exports to the world, broken down by the source
    industry *s*.
- **Base cube.** One OECD query per selection: IMGRVA with the free dimension (exporters, or source areas when
  `va=ALL`) × the leaves of `industry`, for one year. When `importer=ALL`, EXGRVA with `s=_T` is used instead.
- **Source-industry split** (needed for `va_sector`, `vasec` and `vaind`):

  `VA(c, s, e, k, i) = EXGRVA(c, s, e, k) × IMGRVA(i, c, e, k) / EXGRVA(c, _T, e, k)`

  The split is exact for a single exporter. In TiVA, the value-added content per dollar of *e*'s exports of *k* does
  not depend on where they go. These nodes are approximations, and the notes say so:
  - **EU27 node.** It uses the mix of EU27_2020's own EXGRVA. The OECD publishes EXGRVA for aggregate exporters as
    **extra-group** exports (EU27 7,343 against 13,698 for the sum of its members), so the aggregate is never summed
    with its members. The "EU27 (other members)" node (a chosen EU area kept its own node) does not use it: the
    aggregate's mix holds the kept member's exports. It weights each remaining member's own leaf mix by that member's
    flow of each leaf, which is exact.
  - **Aggregate exporter** (`exporter=OECD`, `G20`, `APEC`…). Its mix is the group's own EXGRVA, so it comes from
    the group's exports outside the group.
  - **Other node.** It weights each remaining exporter's own mix, taken at section level (A, B, C, D_E, F, GTN, OTT),
    by that exporter's flow of each leaf. The exporter `W` answers 0 in EXGRVA, and the OECD/WXOECD aggregates are
    extra-group, so neither can stand in for "the rest".
- **Top-N.** Ranking is done per column on the final values; zero and negative values never enter the top. The
  remainder becomes `OTHER`: "Other Small Value Goods" when every exporting leaf is a good, otherwise "Other
  Industries". The `ind` and `vaind` columns show display groups, or leaves when the selection sits inside one group
  (for example `industry=C26`).
- **Aggregate importers.** For an aggregate importer (for example EU27) TiVA measures extra-group imports, and a note
  says so.

### Live check (2026-12-03; `importer=USA&va=CHN&industry=GOODS&year=2024`)

Total **437,044.8** (USD mn).

| Exporters | Value | Exporting industries | Value |
|---|---|---|---|
| China | 325,607.0 | Electrical Equipment | 154,578.1 |
| Other | 43,973.5 | Other Small Value Goods | 92,292.3 |
| Mexico | 29,662.0 | Other Manufacturing | 53,926.4 |
| Vietnam | 16,928.0 | Transport Equipment | 52,721.0 |
| EU27 | 11,485.8 | Textile Products | 51,686.4 |
| Korea | 9,388.4 | Other Machinery | 31,840.7 |

With `industry=ALL` the total is 535,462.3, the OECD's own IMGRVA figure for USA/CHN/W/_T.

Other selections checked:

- `importer=ALL` (world): 2,795,110.9.
- US imports from Mexico by source country:
  - Mexico 228,604.
  - US content 43,265.
  - China 29,662, the same figure as the Mexico exporter node of the USA/CHN Sankey above.
- `va_sector=C&industry=C26` (2023): 79,577.8.
- Germany's imports with US value added, all industries (2022): 171,719.2.
- Heaviest query (`industry=ALL&top=15&cols=` all seven): about 7 s on the first load, 0.2 s from cache.

## 5. `GET /api/econ/trade/vasectors` — Value Added – Sectors

Parameters as in `/va` except `cols`. `top` is capped at 10 exporters, and `va` must be one area.

**Response:**

| Field | Content |
|---|---|
| `title` / `title_pt`, `year`, `years_available`, `unit`, `total`, `top` | as in `/va` |
| `by_sector` | 50 source leaves `{code, label, label_pt, value, share, group, broad, oecd_label}` |
| `by_group` | 21 source display groups |
| `by_broad` | AGR, MIN, MAN, UTL, CON, SRV |
| `by_exporting_industry` | display groups of the exporting industry |
| `matrix` | `{rows (source groups), cols (exporting groups), values[r][c], row_dim, col_dim}` — a 0 cell is a real computed zero, not a missing value |
| `by_exporter` | `{code, label, value, share, gross_exports, va_content_pct, dva, dva_pct, fva, fva_pct, members}` per exporter node |

**DVA and FVA.**

- `gross_exports` is MAINLV `EXGR` of the exporter to the importer, for the activity selection: GOODS = A+B+C, ALL =
  _T, SERVICES = D_E+FTT, or the ISIC code itself.
- `va_content_pct` = the value added from `va` ÷ `gross_exports`.
- `dva_pct` = EXGR_DVA ÷ EXGR.
- `fva` = EXGR − EXGR_DVA. MAINLV publishes EXGR_FVA by partner only against the world. The identity EXGR = DVA + FVA
  holds in TiVA.
- These figures are `null` for the Other node. For "EU27 (other members)" they are the sums of the remaining members'
  own MAINLV figures, not those of `EU27_2020` (which include the kept member); `null` if any member lacks them.

**Live check** (USA/CHN/GOODS/2024):

- Source groups: ELEC 60,324; Trade 54,933; Metals 38,670; Textiles 32,677; Transport & Storage 28,220.
- Broad sectors: manufacturing 249,732; services 132,393; agriculture 21,246.
- China: its value-added content equals its DVA share (82.09%), a consistency check.
- Mexico: DVA 64.05% and FVA 35.95% of its 356,942.7 gross goods exports to the US.

## 6. `GET /api/econ/trade/latest` — latest month

| Param | Values | Default |
|---|---|---|
| `country` | ISO3, ISO2 or name | `USA` |
| `top` | partners listed, 1-60 | `15` |

**Response:**

- `country`, `label`, `label_pt`, `unit`.
- `totals`, which contains:
  - `period`, `adjusted`, `basis` {month_mom: SA\|NSA, yoy_ytd: NSA}.
  - `exports` and `imports`, each {value, prior_month, mom_pct, year_ago, yoy_pct, ytd, ytd_prior, ytd_pct}.
  - `balance` {value, prior_month, change, year_ago, yoy_change, ytd, ytd_prior}.
  - `series`: the last 25 months of {period, exports, imports, balance}.
  - `source`.
- `partners`, which contains:
  - `source`, `source_url`, `period`, `world` {exports, imports}.
  - `groups`: Census EU group.
  - `rows`: [{rank, iso3, code, label, label_pt, exports, imports, balance, total, share_exports, share_imports,
    exports_yoy_pct, imports_yoy_pct, ytd_exports, ytd_imports, ytd_exports_pct, ytd_imports_pct}].
- `as_of` {totals, partners}, `sources` [{name, url, as_of, part}], `notes`, `errors`.

**Rules.**

- **MoM** uses the seasonally adjusted OECD DF_IMTS series. **YoY and YTD** use the not-adjusted series. YTD sums
  January to the latest month; if any month is missing, the YTD is `null`.
- **Totals.** They come from OECD DF_IMTS. When the OECD does not cover the country (for example VNM), they come from
  the partner source's world total, not seasonally adjusted, and a note says so.
- **Partners.**
  - USA: Census `country.xlsx` (NSA, imports on the general-imports basis).
  - BRA: Comex Stat (FOB). The request starts in January two years back, so that in January (latest month = last
    December) the year-ago month and the prior-year YTD are still in the window.
  - Other countries: IMF IMTS (exports FOB, imports CIF).
  - Rows are ranked by exports + imports in the latest month.
  - A partner name that `dsetgeo` (or the small alias table `ectr.NAME_ISO3`) cannot map keeps its publisher's name,
    with `iso3: null`. None of these is above US$ 20 mn a month.
- When totals and partners end in different months, both dates are shown and a note says so.

**Live check:**

- **USA 2026-09** (OECD SA):
  - Exports 209,115 (MoM +2.46%, YoY +12.35%, YTD +14.33%).
  - Imports 344,197 (MoM +2.37%, YoY +27.8%).
  - Balance −135,082.
  - Census partners for 2026-09: Mexico (X 34,094 / M 62,242), Canada, China (9,614 / 31,485), Chinese Taipei,
    Vietnam.
- **BRA 2026-10** (SA):
  - Exports 37,287.4 (MoM +14.0%), imports 27,026.0.
  - Comex Stat partners: China (8,585.9 / 7,528.3), US (4,316.0 / 5,104.1), Argentina.
- **DEU:** OECD totals to 2026-09, IMF partners to 2026-07.
- **VNM:** IMF totals to 2026-07, NSA.

## 7. `GET /api/econ/trade/history` — historical flows

| Param | Values | Default |
|---|---|---|
| `reporter` (or `country`) | ISO3 | `USA` |
| `partner` | ISO3, `EU` (IMF G998) or `ALL` (world, G001) | `CHN` |
| `flow` | `X` exports, `M` imports, `B` balance | `X` |
| `freq` | `A` (from 1948), `Q`, `M` (from 1971) | `A` |
| `rank` | partners in the ranking, 3-20 | `10` |

**Response:**

- `series`: [{period, exports, imports, balance, value (the chosen flow)}].
- `summary` {period, value, yoy_pct, yoy_change}. The year-ago comparison uses the same period type.
- `ranking`: annual figures for the last 25 years over every partner of the reporter.
  - `years`, `basis`, `world` [per year].
  - `rows` [{iso3, label, values[], shares[] (% of the world total), ranks[]}].
  - Rows are the top `rank` partners in the last year, plus the asked partner.
  - For `B`, partners are ranked by total trade.
- `title`, `title_pt`, `notes`, `source`.

The balance is exports FOB − imports CIF on the IMF basis. When the reporter publishes no CIF series, imports are FOB
and a note says so.

**Live check:**

- US exports to China: 2024 143,545.7; 2025 106,308.4 (−25.94%).
- US imports from China, monthly, to 2026-07: 27,070.7 (YoY +2.5%).
- US export ranking 2001-2025: Mexico 15.47%, Canada 15.40%, China 4.86% (3rd).

## 8. `GET /api/econ/trade/concentration` — trade concentration

| Param | Values | Default |
|---|---|---|
| `country` | ISO3 | `USA` |
| `flow` | `X` / `M` | `M` |
| `year` | year | latest BIMTS year (2024) |
| `by` | `partner` / `product` | `partner` |
| `source` | `auto` (BIMTS inside 1995-2024, else IMF), `bimts`, `imf` | `auto` |
| `top` | rows listed, 3-250 | `25` |

**Formula.** HHI = Σ sᵢ², with sᵢ each partner's share in % (0-10,000). Only positive values count, and the world /
rest-of-world rows and IMF groups are left out. The bands are a reading aid only: < 1,000 unconcentrated, 1,000-1,800
moderately concentrated, > 1,800 highly concentrated (the DOJ/FTC 2023 thresholds).

**Response for `by=partner`.**

- `hhi`, `hhi_band` {code, label, label_pt}, `n_partners`, `top1` {code, label, share}, `top3_share`, `top5_share`,
  `top10_share`, `total`.
- `rows` [{rank, code, iso3, label, value, share, cum_share}].
- `history`: [{year, hhi, top1, top1_share, top3_share, top5_share, n_partners}] for every year of the source.
- `source_id` (bimts | imf), `years_available`.

**Response for `by=product`** (BIMTS only).

- `hhi` across HS2 chapters, `n_products`, `top*_share`.
- `partner_hhi_all_products`.
- `rows`: per chapter {hs, code, label, label_full, value, share, partner_hhi, partner_band, top_partner {code, label,
  share}, top3_share, n_partners}.

**Live check:**

- US imports 2024 (BIMTS): **HHI 750**, unconcentrated, across 198 partners. Mexico has 15.38%; the top 3 have 42.72%
  and the top 5 52.17%. The HHI was 855 in 1995, with Canada first.
- Same flow from the IMF: HHI 722 for 2024 and 639 for 2025.
- By product: HHI 797. Chapter 84 has 540,442 with partner HHI 967; chapter 27 (mineral fuels) has partner HHI 2,908,
  with Canada at 52.8%.
- Brazil exports 2024: HHI 1,039, moderate, with China at 28.38%.

## 9. Caching (kv namespace `ectr`)

| Key | TTL | Content |
|---|---|---|
| `ectr:tiva:struct:v1` | 7 days | TiVA areas, activities, version, name |
| `ectr:tiva:years:v<ver>` | 30 days | years of the edition |
| `ectr:tiva:v<ver>:<IMGRVA\|EXGRVA>:<who>:<year>` | 30 days | base cube (free dimension × 50 leaves) |
| `ectr:tiva:v<ver>:EXGRVA-S:…` / `EXGRVA-SEC:…` / `MAINLV:…` | 30 days | source-industry splits, section mixes, DVA/FVA |
| `ectr:imts:<areas>:<start>` | 12 h | OECD DF_IMTS monthly totals |
| `ectr:bimts:v1:…`, `ectr:bimts:struct:v1` | 30 days / 7 days | BIMTS cubes and labels (HS chapters, partners, years) |
| `ectr:imf:pair:…`, `ectr:imf:partners:…`, `ectr:imf:world:…` | 1 day (monthly) / 7 days (annual) | IMF IMTS |
| `ectr:census:v2` | 1 day | Census workbook: the last two calendar years (~240 KB) |
| `ectr:comex:<flow>:<from>:<to>` | 12 h (`comexstat.TTL`) | Comex Stat by country |

`kvcache.cached` serves the stale copy (`stale: true`) only when a refresh fails with `SourceError`. The largest
entries are about 300 KB (IMF monthly partners of one reporter, the 15-exporter EXGRVA split).

## 10. ASK exposure and wiring

Every route is public economic data with no personal input:

- `ai_exposure.ROUTES` gets `"ectr"` with all six patterns `PUBLIC`.
- `KV` gets `"ectr": PUBLIC`.
- No `PUBLIC_WHEN` / `SIDE_EFFECT_WHEN` / `REDACT` is needed.
- `sources_inventory.INVENTORY` gets `oecd_tiva`, `imf_imts` and `census_trade`.
- Then regenerate `docs/sources.md`.

`app.py` already lists `ectr` in `ROUTE_MODULES`.

## 11. Known limits

- TiVA is a model (input-output estimates). The 2026 edition ends in 2024, and the years before 2020 are 1995, 2000,
  2005, 2010 and 2015 only.
- The source-industry split is exact for single exporters only. The EU27, aggregate-exporter and Other nodes are
  approximations, labelled in `notes`.
- `importer=ALL` has one World node. `va=ALL` needs a fixed exporter and has no `vasec` / `vaind` columns.
- The OECD rate limit on `sti-public` is not documented separately. The 3 s pacing and the 30-day cache keep a busy
  session well under the public host's limits. A first load of a new selection can answer `loading` once or twice.
- IMF IMTS lags about three months. Countries that do not report are partly estimated by the IMF.
- Partner names from Census or Comex Stat that cannot be mapped keep their own name with `iso3: null` (all tiny).
- Census `country.xlsx` changes with each release (annual revisions in June). A changed header gives a clear 502, not
  wrong numbers.
