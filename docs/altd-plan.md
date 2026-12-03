# ALTD: alternative data and PersonalBB Second Measure — feasibility plan

User request of 2026-12-03: plan the alternative-data feature to what is feasible (new dependencies and custom
scrapers / connectors allowed) and build PersonalBB Second Measure. The design contract for the code is
`docs/altd.md`; BACKLOG section "ALTD". Every source below was checked live on 2026-12-03 (stdlib scripts, no keys,
no sign-ups); the research notes are summarised here, not linked, because they lived in a session scratchpad.

## 1. The premise, restated honestly

> Compare data-driven KPI estimates with consensus intra-quarter, and dive into the drivers of company performance
> with timely, low-latency data.

What a free, personal terminal can and cannot do:

| Wanted | Feasible free? | How PersonalBB does it |
|---|---|---|
| Company-level card spend (observed sales, transactions, customers, ATV) | **No.** Bloomberg Second Measure, Consumer Edge (incl. Earnest), Facteus, YipitData, M Science are paid; no free sample with merchant names exists | (a) a *modeled* company signal from free category card panels × store footprint; (b) the user imports a licensed panel feed (CSV) and the same screens compute the real metrics |
| Category card / payment spend | **Yes** (US aggregate + Brazil by activity) | Chicago Fed CARTS, Visa SMI (FRED), Census retail (FRED mirrors / econ session), Stone IVS, BCB Pix P2B, IBGE PMC |
| Spend by income cohort | **Macro only** (US) | NY Fed EHI (Numerator receipt panel, low / middle / high income × retail, food, gas); company-level cohorts need an imported feed |
| Foot traffic (visits) | **No.** Placer.ai, Advan, SafeGraph, Dewey are paid; Placer's robots and ToS forbid automation; Google / Yelp review counts may not be stored | store footprint and openings from All the Places (store-locator listings, labelled "store count", never "traffic") |
| Web traffic (Similarweb) | **No.** Similarweb has no free API (the DigitalRank key is gone, data.similarweb.com returns 403, ToS ban scrapers) | Tranco popularity rank, Google Trends (unofficial), Wikipedia pageviews — labelled rank / interest / attention, never visits |
| Mobile app data (Apptopia, Sensor Tower) | **Partly.** No free downloads / MAU; public stores expose ranks and counters | daily capture of iOS chart ranks and rating counts, Google Play installs counter — history starts when capture starts |
| Healthcare prescriptions (Symphony, IQVIA) | **Lagged only.** No free weekly scripts | CMS Medicaid SDUD and Medicare Part D / B quarterly (4–5 months behind), FAERS and NADAC as signals — phase 3 |
| Reported KPIs (truth) | **Yes** | SEC XBRL revenue (fiscal periods by start / end, Q4 = FY − 9M), 8-K EX-99.1 KPI extraction (comps, system-wide sales), manual entries |
| Consensus | **Current yes, history partial** | Yahoo earningsTrend + TradingView, captured daily from now on (point in time); TradingView `revenues_fq_h` backfills about 23 quarters; KPI consensus (comps) is manual |

So **PersonalBB Second Measure** is not a data purchase: it is the engine and the unified data model —
fiscal calendars, reported KPIs, point-in-time consensus, normalised signal series, estimate adjustment, statistics,
quarter-to-date tracking — that turns whatever data is available into the KPI-nowcast and thesis-validation screens,
and that becomes a true observed-sales product the day the user imports a licensed panel.

## 2. The six reference datasets → feasible sources

| # | Reference dataset | `(DATA_SOURCE)` filled with | Phase | Notes |
|---|---|---|---|---|
| 1 | PBB Second Measure consumer transaction analytics | **PersonalBB Second Measure** = modeled observed sales (store-count y/y × category card y/y) + licensed feed analytics (observed sales, transactions, customers, ATV, per-customer metrics, cohorts, product mix) | 1 | `altd_model`, `spend`, `smfeeds`, `secondmeasure`; DEMO feed is synthetic and says so |
| 2 | Consumer transaction data — US panel and European panel | **US:** Chicago Fed CARTS (card-based nowcast, weekly), Visa Spending Momentum (FRED), Census MARTS/MRTS (FRED mirrors, econ session), NY Fed EHI (income cohorts). **Brazil:** Stone Índice do Varejo (acquirer cards + Pix by activity), BCB Pix P2B by CNAE, IBGE PMC. **Europe (phase 2):** CaixaBank Research real-time economy CSVs (Spain, personal use only), ONS / Revolut card spending (UK) | 1 (US, BR) / 2 (EU) | aggregate panels, not company panels; each series says `basis` |
| 3 | Foot traffic | **All the Places** (weekly store-locator runs: unit count, openings, closures) + TSA throughput and Kastle occupancy as macro context (phase 2) | 1 (counts) / 2 (openings diff, TSA) | spider breaks and renames are cleaned and flagged; coverage = ATP count ÷ reported units |
| 4 | Similarweb web traffic | **Tranco** rank history, **Google Trends** (unofficial, 8 s pacing, anchor term), **Wikipedia** pageviews; CrUX tiers and Cloudflare Radar (free token) optional | 1 | live check 2026-12-03: Google answers a scripted session with `USER_TYPE_SCRAPER`, so the Trends signal reads "error" in live runs (the app does not disguise itself as a browser); the official Google Trends API alpha can replace the client with the same output shape. Wikipedia pageviews carry the web signal meanwhile (WING domestic comps: corr 0.76 over 20 quarters) |
| 5 | Mobile app data | **Apple** iTunes RSS charts + lookup (ratings count), **Google Play** details page (installs counter, ratings) — captured daily | 1 | Play chart ranks need the robots-disallowed batchexecute call: not built |
| 6 | Healthcare prescription data (Symphony) | **CMS** Medicaid SDUD + Medicare Part D / B quarterly + openFDA (FAERS, NDC) + NADAC; England EPD and ANVISA SNGPC optional | 3 | 4–5 months behind; payer slices, gross pre-rebate dollars |

## 3. Screens

1. **`ALTD` — company alternative data** (`WING US Equity ALTD`). The old `ALTD` alias of `ALT` (Brazilian macro
   alt data) moves to this screen; `ALT` keeps its name.
   - *Overview*: mapped datasets with status, latest y/y and sparkline; reported KPIs; next report date; headline
     nowcast vs consensus.
   - *Quarter-To-Date*: the open fiscal quarter, days elapsed, each signal's QTD y/y (364-day lag), cumulative
     y/y line, bias-adjusted estimate vs consensus.
   - *KPI Correlation* (the WING reference): reported KPI vs data source, consensus and estimate-adjustment toggles,
     2Y / 3Y / 5Y / Max, growth y/y lines + difference bars, fiscal-period table, correlation / R² / MAE /
     direction-hit / beat-the-consensus statistics, out-of-sample only.
   - *Trend Analysis* (the SBUX reference): provider → metric check-box tree (Second Measure, store footprint,
     web, apps, licensed feed), Growth / Period / range, break out by brand (multi-brand mappings) and, with a feed,
     by income band / channel / new vs returning.
   - *Inflection*: smoothed y/y with turning points, acceleration state and z-score per signal.
   - Manual entry of KPIs and KPI consensus (comps) and per-ticker mapping overrides.
2. **`SMF` — PersonalBB Second Measure data feeds** (aliases `SMDF`, `PBSM`).
   - *Panels*: category spend heatmap (US / BR), CARTS / Visa nowcasts, income cohorts (EHI).
   - *Feeds*: import a licensed CSV with a column-mapping preview; create the DEMO feed.
   - *Observed*: sales, transactions, customers, ATV, per-customer metrics and y/y for a brand.
   - *Product Mix* (the Netflix reference): share of new sign-ups by plan from price-point matching.
   - *Cohorts* (the Walmart reference): y/y observed sales by income band, normalised by active panel members.

## 4. Phases and backlog

**Phase 1 (this build, BACKLOG ALTD-0 / 1 / 2)** — stdlib only:
- `altd_model` (math), `altd_truth` + `sources/kpi8k` (fiscal periods, XBRL revenue, 8-K KPIs for WING, SBUX, WMT,
  CMG, MCD and a generic comps rule, PIT consensus capture with TradingView backfill).
- `spend` + `sources/carts`, `stone_ivs`, `sidra_pmc`, `nyfed_ehi`, `bcb_pix` (category panels).
- `sources/tranco`, `gtrends`, `appstores`, `alltheplaces`, `wikiviews` + `altd_capture` (daily capture poller,
  ATP history backfill).
- `altd_entities` (curated map: WING, SBUX, CMG, MCD, DPZ, YUM, WMT, COST, TGT, NFLX, AMZN, DG, MGLU3, LREN3, ASAI3,
  RADL3, PGMN3, AZZA3 …) + `altd` routes.
- `smfeeds` + `secondmeasure` (import, observed metrics, cohorts, Netflix price-point classifier, DEMO feed,
  `spend_index()` hook for the econ session's WMA screen).
- UI `ALTD` and `SMF`.

**Phase 2 — more breadth (proposed items):**
- ALTD-3 Europe panels (CaixaBank RTE, ONS / Revolut) and the Spain / UK category map.
- ALTD-4 ATP openings and closures (GeoJSON diff with spatial fallback), coverage vs reported units each quarter.
- ALTD-5 Kastle office occupancy as macro context (TSA daily throughput is being considered by the econ session for
  its WMA screen; ALTD reuses it from there instead of building a second copy).
- ALTD-6 Hiring per company (Greenhouse, Lever, Ashby, SmartRecruiters, Workday CXS, Gupy), Steam players,
  developer adoption (GitHub stars, PyPI / npm downloads) as more `provider`s in the Trend tree.
- ALTD-7 KPI consensus import (CSV) and Alpha Vantage `EARNINGS_ESTIMATES` with the user's own free key (deeper
  consensus history); Finnhub earnings calendar.
- ALTD-8 Android chart ranks only if the user accepts the robots.txt / ToS risk (off by default).

**Phase 3 — healthcare and documents:**
- ALTD-9 `RX` screen: CMS SDUD, Part D / B quarterly, FAERS, NADAC, ticker ↔ labeler map with effective dates.
- ALTD-10 PDF link-outs parsed (BofA Consumer Checkpoint income terciles, NRF Retail Monitor) — needs **pypdf**.
- ALTD-11 Parquet feed import (vendor deliveries are often Parquet) — needs **pyarrow**.

## 5. Dependencies that need the user's approval (none used in phase 1)

| Library | Why | Size / license | Used for |
|---|---|---|---|
| `pypdf` | stdlib zlib text extraction works on some BofA PDFs and fails on NRF and BBVA | ≈ 0.3 MB wheel, BSD-3-Clause | ALTD-10 |
| `pyarrow` | Parquet deliveries from panel vendors; stdlib cannot read Parquet | ≈ 25–40 MB wheel, Apache-2.0 | ALTD-11 |
| (alternative) `duckdb` | Parquet + SQL over large panel files, also Overture / Foursquare POI | ≈ 20 MB wheel, MIT | ALTD-11 alternative |

Neither is added until the user says yes in a conversation (CLAUDE.md §3); phase 1 imports CSV / CSV.GZ only.

## 6. Terms of service and labelling

- Unofficial endpoints (Google Trends, Yahoo, TradingView, iTunes RSS / lookup, Play details, Tranco API alpha,
  Stone and Chicago Fed static files, All the Places) are used at low volume, paced through `net`, cached, behind
  canaries, for personal use and never redistributed. Fiserv SBI, Zacks, Nasdaq articles, Similarweb, Placer.ai,
  Reddit, Box Office Mojo and Google Places / Yelp counts are **not** automated (their terms forbid it).
- FRED marks CARTS and Visa SMI as copyrighted: personal use with citation. CaixaBank: personal use only. Tranco
  includes CC BY-NC data. All shown with their source and link.
- Imported panel data is the user's licensed data: stored in its own SQLite file under `state/smf/`, classified
  PERSONAL for the assistant, never part of the shared caches, never uploaded.
- Labels: "modeled observed sales", "store count (store-locator listings)", "popularity rank", "search interest",
  "pageviews", "rating flow", "installs counter"; never "visits" or "downloads" unless a feed measures them.

## 7. Risks

- **Signal quality.** Category y/y explains industry swings, not share shifts; store growth is not traffic
  (Wingstop units +11 % while domestic comps −5.4 % in Q3 2026). The KPI Correlation statistics are shown so the
  user sees how good each signal really is, out of sample.
- **Short histories.** App ranks and counters and the consensus snapshots start the day capture starts; the
  screens say "capturing since …" instead of drawing an empty chart.
- **Breakage.** Scraped endpoints and spiders change without notice: canaries, flags (`zero`, `spike`,
  `level_shift`), stale copies served with a badge.
- **Fiscal calendars.** 52/53-week years, derived Q4s and vendor period labels are mapped by period end (±10 days),
  never by labels.
- **Vendor differences.** Consensus vendors disagree; a history never mixes vendors (TradingView history is marked
  `origin: tv_history`; captured snapshots keep their source).
