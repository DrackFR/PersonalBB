# OpenBB ODP data providers vs PersonalBB (research notes, 2026-11-09)

Scope: `OpenBB-ODP\openbb_platform\providers\*` (read-only, nothing executed). PersonalBB side taken ONLY from
`README.md`, `docs/fincept-review.md`, `docs/paid-data-sources.md`, `BACKLOG.md`. Where those docs do not say whether
something exists, it is marked **(verify)**; I did not read PersonalBB code.

Conventions: effort S = about a day, M = a few days, L = a week+, for a **stdlib-only** worker (urllib/json/csv/xml.etree/zipfile).
"Stability" = my read of how fragile the upstream is from the code (official API vs scraped/undocumented).

---------------------------------------------------------------------------------------------------------------------

## 0. Provider inventory (what OpenBB actually implements)

Fetcher counts come from `models/*.py`, `__init__.py` and sub-folders. `eia` and `government_us` have no flat `models/`
folder (EIA: `openbb_us_eia/models/<family>/`, about 240 files; government_us: `congress/`, `treasury/`, `usda/`).

| Provider | Auth | Rough size | Nature of upstream |
|---|---|---|---|
| sec | none (User-Agent with contact required; code ships a placeholder) | 45 fetchers, 38k LOC | official EDGAR: `data.sec.gov` JSON, Archives XML/HTML, `efts` full-text, bulk zips |
| cftc | optional Socrata app token (`$$app_token`) | 19 fetchers | official CFTC Public Reporting (Socrata) + DTCC Public Price Dissemination (public) |
| federal_reserve | none | ~110 fetchers (11 regional Fed families + FFIEC) | mix: NY Fed JSON API (official), Fed Data Download Program CSV, many scraped regional XLS/CSV |
| fred | FRED key | ~40 fetchers | official FRED API v1 + GeoFRED + new v2 bulk release endpoint |
| imf | none | 14 fetchers | official IMF SDMX 3.0 (`api.imf.org`) + PortWatch ArcGIS FeatureServer |
| oecd | none | 12 fetchers | official OECD SDMX v2 (`sdmx.oecd.org/public/rest`) |
| ecb | none | 11 fetchers | official ECB SDMX (`data-api.ecb.europa.eu/service`) + 2 small non-SDMX feeds |
| finra | none | 8 fetchers | api.finra.org Query API (official, POST JSON) + TRACE (XSRF-token scrape) + Morningstar-hosted lookup (scrape) |
| cboe | none | 13 fetchers | `cdn.cboe.com` JSON/CSV delayed-quote feeds (undocumented but CDN-hosted) + `www.cboe.com` CSV |
| nasdaq | none | ~50 fetchers (incl. 15 Nordic) | unofficial `api.nasdaq.com` JSON with browser-like headers + nasdaqtrader symbol files |
| tmx | none | ~40 fetchers | `money.tmx.com` GraphQL scrape through `curl_cffi` (Chrome impersonation) |
| famafrench | none | 6 fetchers | Ken French data library zips of CSV (stable academic site) |
| bls | optional BLS key (raises limits only) | ~35 fetchers | BLS API v2 + parsed news-release HTML/XLSX + bundled ~1.1M-series catalog |
| eia | EIA key (free) | ~240 dataset fetchers + STEO + WPSR | official EIA Open Data API v2 + `ir.eia.gov/wpsr/psw*.xls` |
| jodi | none | 14 fetchers | jodidata.org bulk zip/CSV (oil) + publisher API (gas) |
| deribit | none (public endpoints) | ~25 fetchers | official Deribit public REST (`/api/v2/public/*`) + WebSocket helper |
| government_us | none | congress 15 + treasury 14 + usda ~65 | TreasuryDirect/FiscalData/FedInvest, GovInfo bulk, Voteview, USDA FAS PSD + ERS |

---------------------------------------------------------------------------------------------------------------------

## 1. Provider by provider

### 1.1 SEC (`sec/openbb_sec`)

Models: AdviserDocuments, AdviserFirms/Individuals (IAPD search), AdviserUniverse, BalanceSheet(+Growth), CashFlow(+Growth),
IncomeStatement(+Growth), CikMap, CompanyFilings, CompareCompanyFacts, EquityFtd, EquitySearch, Form13FHR, FullTextSearch,
HtmFile, InsiderTrading, InstitutionsSearch, LatestFinancialReports, ManagementDiscussionAnalysis, NportDisclosure,
NportFundMetrics, RssLitigation, SchemaFiles, AsFiledStatements, BeneficialOwnership, CompanyOverview, Disclosures,
ExecutiveCompensation, Exhibit, Filing, LegalProceedings, ManagementProfiles, PayVersusPerformance, RiskFactors,
SegmentRevenue, SicSearch, SymbolMap.

Upstream and parsing (all keyless; SEC requires a descriptive User-Agent):
- **Rate limit**: `utils/ratelimit.py` is a process-wide slot reservation at **9 req/s** (env `OPENBB_SEC_REQUESTS_PER_SECOND`);
  the form4 code also detects the "Traffic Limit" body (SEC bans for 10 minutes). Reusable idea: one global limiter for
  all sec.gov hosts, not per call site.
- **Ticker/CIK maps**: `https://www.sec.gov/files/company_tickers.json` (sorted by market cap), `company_tickers_mf.json`
  (mutual fund/ETF series+class ids), `https://www.sec.gov/Archives/edgar/cik-lookup-data.txt` (latin-1, `name:cik:` lines;
  used for "institutions search").
- **Filings index**: `https://data.sec.gov/submissions/CIK{cik}.json` plus the older `files[]` pages; `complete_submission_url`
  built from accession number.
- **Form 4 insider trading** (`utils/form4.py`): list Form 4 filings for the issuer, then download each XML
  `ownershipDocument`. `clean_xml` strips backslashes, "/s/ " and unescaped `&` before parsing (real filings are malformed).
  Output rows are non-derivative and derivative transactions joined with reporting-owner flags (director/officer/10% owner/
  other + officerTitle), transaction code (A, C, D, E, F, G, H, I, J, L, M, O, P, S, U, W, X, Z map is in the code),
  acquired/disposed, price, shares, owned-after, direct/indirect, nature of ownership, exercise/expiration dates,
  underlying security, footnotes, timeliness (E/L). Default window 120 days. Each filing is a separate download, so
  the rate limiter matters.
- **13F-HR** (`utils/parse_13f.py`, `models/form_13FHR.py`): candidates from submissions (only `report_date >= 2013-06-30`;
  earlier filings are not structured). Fetch the complete-submission `.txt`, regex out `<informationTable>`, strip `ns1:`/`n1:`
  prefixes, XML-parse `infoTable` rows (nameOfIssuer, cusip, titleOfClass, value, shrsOrPrnAmt{sshPrnamt,sshPrnamtType},
  putCall, investmentDiscretion, votingAuthority{Sole,Shared,None}), aggregate by (period, issuer, cusip, class, type,
  putCall, discretion) and compute portfolio weight. This is fully stdlib-portable (xml.etree + dict aggregation).
- **13F filer universe** (`utils/helpers.py:_fetch_13f_filers`): scrape the SEC "form-13f-data-sets" listing page for the newest
  `*_form13f.zip`, then read SUBMISSION/COVERPAGE/SUMMARYPAGE members (TSV) to get CIK, name and total portfolio value (AUM).
  **Reusable trick**: `_zip_member_text` reads only the end-of-central-directory, the central directory and one member via HTTP
  `Range` requests, then `zlib.decompress(raw, -15)`; the code itself uses plain `urllib` for this. The same data set contains
  INFOTABLE.tsv, which would allow the reverse lookup "who holds CUSIP X" that OpenBB does not offer.
- **N-PORT** (`models/nport_disclosure.py`, `nport_fund_metrics.py`): series id from `company_tickers_mf.json`, filing list from
  `efts.sec.gov/LATEST/search-index?q={seriesId}&forms=NPORT-P,N-MFP,...`, XML parsed with xmltodict; N-MFP money-market funds
  handled in `utils/nmfp.py`. Series names come from the N-PORT structured data set zip via the same range-read trick.
- **Fails-to-deliver**: `https://www.sec.gov/data.json` catalogue entry titled "Fails-to-Deliver Data" lists semi-monthly zips
  (pipe-delimited `SETTLEMENT DATE|CUSIP|SYMBOL|QUANTITY|DESCRIPTION|PRICE`).
- **Full-text search**: `https://efts.sec.gov/LATEST/search-index?...` (form type, date range, entity).
- **XBRL**: `data.sec.gov/api/xbrl/companyfacts/CIK{cik}.json` -> standardized statements (`utils/company_facts.py`,
  `statement_schema/`), and `data.sec.gov/api/xbrl/frames/{taxonomy}/{fact}/{unit}/CY{year}[Q?]` for cross-sectional screens
  (`utils/frames.py`, quarterly de-cumulation of YTD facts, calendar-period alignment).
- **Document parsers** (largest code, 8k-line html2markdown, 2.9k-line non_xbrl_parser): 10-K/10-Q item sections (regex on
  `Item 1A`, `Item 7` etc.), risk factors, MD&A, legal proceedings, segment revenue, DEF 14A (beneficial-owner table, executive
  compensation, pay-versus-performance from the proxy's inline XBRL, management profiles), as-filed statements.
- Others: taxonomy explorer (`schema_files`, 25 taxonomy families), IAPD adviser search (`api.adviserinfo.sec.gov/search`, ADV
  reports), litigation releases RSS, SIC code table, latest financial reports via the SEC data catalogue.
- Stability: **official and stable** (EDGAR endpoints), except HTML/markdown section parsing which is inherently heuristic.

### 1.2 CFTC (`cftc/openbb_cftc`)

Models: Cot, CotSearch, CotIndex, CotMovers, CotPositioning, CdsIndexTrades, FxForwardCurve/Points/Trades, FxImpliedVol,
FxOptionTrades, HistoricalFixings, OisCurve, OisCurveHistory, OisForwardCurve, OisPolicyPath, SwapSummary, SwapTrades,
SwapValuation.

- **COT**: Socrata resources on `publicreporting.cftc.gov/resource/<id>.json` with `$where=Report_Date_as_YYYY_MM_DD between ...`,
  `$limit=1000000`, `$order=...`. Dataset ids in `utils/constants.py`: legacy futures-only `6dca-aqww`, legacy combined
  `jun7-fc8e`, disaggregated futures-only `72hh-3qpy`, disaggregated combined `kh3c-gbw2`, TFF futures-only `gpe5-46if`,
  TFF combined `yw9f-hn96`, supplemental `4zgm-a668`. Without a token the IP may be throttled; token goes as `$$app_token`.
  Search by contract name, commodity, subgroup or CFTC code (`13874+`, SQL LIKE with `%2B` escaping).
- **COT positioning index** (`models/cot_index.py`): for each trader group (large specs, small specs, commercials) compute the
  net position series and score = `100*(latest - min)/(max - min)` over the window; zones: <=15 "under-owned", >=85 "crowded"
  (commercials inverted to "exposed/heavily hedged"). `cot_movers` ranks the largest weekly score moves. Curated 39-market
  universe in `utils/cot_markets.py` (S&P, Nasdaq, Dow, Russell, 2/5/10/30Y, USD, EUR, JPY, GBP, CHF, BTC, gold, silver, copper,
  PGM, nat gas, gasoline, WTI, Brent, corn, soy, sugar, wheat, soy oil/meal, coffee, cocoa, cotton, lumber, OJ). BRL is not in the
  curated list but is reachable through search.
- **DTCC PPD swap data** (`utils/dtcc.py`): `https://pddata.dtcc.com/ppd/api/cumulative/CFTC/{asset}` manifest and one zip per day
  with a 110-column CSV; retention about 366 days, earliest 2023-12-29. Built on top: OIS curves by central-bank index (incl.
  **BRL/CDI**, with a Brazil BUS/252 business-day calendar in `utils/br_calendar.py`), forward-starting OIS "policy path",
  FX forward points (incl. **USDBRL NDF**), FX implied vol, CDS index tape.
- **Historical fixings** (`utils/fixings.py`): about 30 overnight benchmark rates pulled from their central banks (SOFR/EFFR via NY
  Fed, CORRA via BoC Valet, ESTR via ECB, SONIA via BoE IADB, TONA via BoJ, TIIE via Banxico, **CDI via BCB SGS 12**, SARON via
  SNB, SORA, MIBOR, IBR, ZARONIA, THOR, RBA tables, PRIBOR, HIBOR, KOFR, BUBOR, SHIBOR...). Several are HTML/XLS scrapes.
- Stability: COT = **official/stable**. DTCC PPD = official public but bulky and with a 10k-record truncation on the search
  endpoint. Fixings = mixed, individually fragile.

### 1.3 Federal Reserve (`federal_reserve/openbb_federal_reserve`)

Core fetchers: CentralBankHoldings (SOMA), FederalFundsRate, OvernightBankFundingRate, Sofr, TreasuryRates (H.15), YieldCurve (H.15),
MoneyMeasures (H.6), PrimaryDealerPositioning, PrimaryDealerFails, InflationExpectations (Philadelphia Fed), FomcDocuments,
FedData (generic Data Download Program), MoneyMarketFunds, InternationalPortfolioInvestment, CountryExposure, plus FFIEC bank
regulatory data (BHCPR, call reports, UBPR, peer groups, institutions) and about 110 regional Fed models.

- **NY Fed Markets API** (`utils/ny_fed_api.py`, base `https://markets.newyorkfed.org/api`): keyless JSON. Endpoints covered: reference
  rates (`rates/secured/{sofr,tgcr,bgcr,sofrai}`, `rates/unsecured/{effr,obfr}` with `search.json?startDate=..`), repo / reverse
  repo operations (RRP) by security and term, securities lending, agency MBS operations, central-bank liquidity swaps, SOMA
  holdings (`soma/summary`, `soma/agency/get/..`, `soma/tsy/get/..`, as-of dates, CUSIP lookup), primary dealer statistics
  (`pd/get/<series>.json`, e.g. fails `PDFTR-UST...`, positions `SBP2013`/`SBP2001`), guide sheets.
- **Data Download Program** (`utils/ddp.py`): keyless CSV. Scrapes `https://www.federalreserve.gov/datadownload/Choose.aspx?rel=H15`
  to learn the per-table "package" hash, then `Output.aspx?rel=..&series=<hash>&filetype=csv&layout=seriescolumn`; release metadata
  from `Output/{rel}/Metadata/{rel}_struct.xml`; release schedule JSON at `data/statcalendar.json`. So any Fed statistical
  release (H.15, H.6, H.8, G.17, G.19, H.4.1...) is reachable keyless. The package hash is scraped, so semi-stable.
- **FOMC**: `www.federalreserve.gov/json/calendar.json`; FOMC documents; Beige Book pages (`monetarypolicy/beigebook{year}.htm`).
- **Regional Fed (scraped, many XLSX/CSV)**: Atlanta (GDPNow, sticky CPI, wage tracker, business inflation expectations,
  Taylor-rule, market probability tracker), Chicago (NFCI, CFNAI, CFLMI, BBKI, MEI, farmland values), Cleveland (inflation
  nowcast, median CPI, systemic risk), NY (Empire State survey, GSCPI, SCE consumer expectations, MCT, nowcast, market expectations
  SMP/SPD reports, household debt and credit), Philadelphia (ADS index, SPF, Livingston, GDPplus, business surveys), Richmond,
  Kansas City (FSI, labor LMCI, ag credit), Dallas (energy/TMOS/TSSOS surveys, trimmed-mean PCE, weekly economic index, lithium,
  global economic indicators), Minneapolis, San Francisco (term premium, news sentiment, proxy funds rate, short-rate path,
  TFP), St. Louis (financial stress and price-pressure indexes, FRED panel). Most use direct file URLs under each bank's
  `/-/media/` path, so they break whenever a bank reorganises its site. Stability: **fragile**.
- **FFIEC/FDIC-style bank data** (`ffiec.py`, `utils/ffiec*`, `utils/fry9c_structure.py`): call reports, BHCPR, UBPR peer groups
  via `cdr.ffiec.gov` and `www.ffiec.gov/npw`. US bank financials only.
- Treasury yield curve here is H.15 CSV; money-measure M1/M2 is H.6 CSV; MMF holdings via `releases/efa`; TIC portfolio
  investment and FFIEC 009 country exposure (US banks' claims on, e.g., Brazil).

### 1.4 FRED (`fred/openbb_fred`) - key required

- Models: Series, Search (full text / series id / release), ReleaseTable, Regional (GeoFRED, `api.stlouisfed.org/geofred`),
  plus curated bundles: Ameribor, SOFR/FFR/OBFR/IORB/DWPCR/SONIA/TBFFR/TMC/FFRMC (rates), CommercialPaper, BondIndices (ICE BofA),
  HighQualityMarket and Spot (Treasury **HQM corporate curves**, par vs spot, from `utils/corporate_spot_rates.csv`), TIPS yields,
  MortgageIndices, CommoditySpotPrices, CPI (country, including `harmonized_cpi.csv`), PCE, NFP, RetailPrices (BLS average prices
  JSON per region), UMich survey, regional manufacturing outlooks (NY, Texas, Chicago), SeniorLoanOfficerSurvey, Fed
  projections (SEP), EuroShortTermRate, EcbInterestRates, BalanceOfPayments, EconomicCalendar (scrapes
  `fred.stlouisfed.org/releases/calendar?...`).
- Also a new **v2 bulk endpoint** `https://api.stlouisfed.org/fred/v2` (`utils/v2.py`, `release_observations`): all series of a release
  with their observations in paged calls (500k rows per page, up to 12 pages).
- Rate limiting (`utils/rate_limiter.py`): minimum 0.6 s between calls, up to 4 retries with exponential backoff on 429, 5-min
  in-memory TTL cache with single-flight (in-flight de-duplication). PersonalBB's `net.py` already has equivalents.
- Stability: **official**. Nearly all "curated bundle" fetchers are fixed series-id lists: a catalogue/preset problem, not new code.

### 1.5 IMF (`imf/openbb_imf`)

- New **IMF SDMX 3.0** API `https://api.imf.org/external/sdmx/3.0` (dataflow queries, constraint checks per dimension), with a
  prebuilt metadata cache (`assets/imf_cache.json.xz`) generated by `generate-imf-cache`.
- Models: AvailableIndicators / EconomicIndicators (any `dataflow::indicator` symbol, e.g. `CPI::CPI_CP01`), BalanceOfPayments,
  ConsumerPriceIndex (COICOP breakdown, per country), **DirectionOfTrade** (IMTS dataflow, bilateral exports/imports/balance by
  partner), presentation tables (`H_<dataflow>_...` hierarchical code lists -> table layout with parent/child indent).
- **PortWatch** (ArcGIS FeatureServer at `services9.arcgis.com/weJ1QsnbMYJlCHdG/...`): Daily_Ports_Data, Daily_Chokepoints_Data,
  Container_Metrics, Monthly_TradeNow, Daily_Trade_Data_REG, portwatch_disruptions_database, sankey_data. Paging with
  `resultOffset`/`resultRecordCount`. PortWatch lines are already used by PersonalBB's KRNS.
- Stability: SDMX = **official**; PortWatch = official-but-undocumented ArcGIS services (stable in practice).

### 1.6 OECD (`oecd/openbb_oecd`)

- SDMX v2 `https://sdmx.oecd.org/public/rest/v2` and v1-style `.../rest/data/<agency>,<dataflow>,<ver>/<key>`; dataflow ids used:
  **DF_CLI** (composite leading indicator: `FREQ=M, MEASURE=LI, ADJUSTMENT=AA|NOR, TRANSFORMATION=IX|GY, METHODOLOGY=H`),
  DF_RHPI_TARGET (house prices), DF_QNA (real/nominal GDP), DF_IALFS_UNE_M (unemployment), DF_FINMARK (share price index),
  DF_KEI (interest rates), DF_EO (GDP forecast / Economic Outlook), DF_PRICES_ALL (CPI), DF_BOP.
- A generic query builder validates dimensions against cached metadata and uses `lastNObservations`. Stability: **official**,
  heavily rate-limited by OECD (PersonalBB already paces 3 s).

### 1.7 ECB (`ecb/openbb_ecb`)

- SDMX REST `https://data-api.ecb.europa.eu/service`. Models: YieldCurve (YC dataflow; **spot / par / instantaneous-forward**,
  AAA vs all ratings, 3m..30y), EuroShortTermRate (EST), EcbInterestRates (FM), MfiInterestRates (MIR bank lending/deposit rates),
  CurrencyHistorical (EXR), CurrencyReferenceRates (`eurofxref-daily.xml`), BalanceOfPayments, EconomicIndicators (any
  `dataflow::key`), EconomicCalendar (`ecb.europa.eu/press/calendars/statscal`), EligibleAssets (Eurosystem marketable
  collateral list, `paym/coll/assets/html/dla/ea_MID...`).
- Stability: **official**.

### 1.8 FINRA (`finra/openbb_finra`)

- **Query API** `POST https://api.finra.org/data/group/{group}/name/{dataset}` with JSON body (`fields`, `domainFilters`,
  `compareFilters`, `offset`, `limit` <= 5000); total in the `record-total` response header; HTTP 204 = empty. Datasets used:
  `otcMarket/consolidatedShortInterest` (semi-monthly short interest: settlement date, shares short, previous, change, average
  daily volume, days to cover, revision/split flags) and `otcMarket/weeklySummary` (ATS and OTC weekly volume by symbol,
  `summaryTypeCode` ATS_W_SMBL / OTC_W_SMBL, tier T1/T2/OTCE; dark-pool style data). No credentials for these public datasets.
- **TRACE** (corporate/agency bond prints; `services-dynarep.ddwa.finra.org/public/reporting/v2/data/group/FixedIncomeMarket/name`):
  needs an XSRF token from a first request plus Origin/Referer headers; retry on 502/503/524. **Semi-scraped**.
- **Equity list/search/info**: `finra-markets.morningstar.com` (scraped, throttle waits of 30 s) with a bundled securities list.
- Stability: Query API = **official**; TRACE and symbol lookups = **fragile**.

### 1.9 Cboe (`cboe/openbb_cboe`)

- **Index quotes/history**: `cdn.cboe.com/api/global/delayed_quotes/quotes/all_us_indices.json`, `us_indices/daily_prices/{SYM}_History.csv`
  (VIX, VIX9D, VIX3M, VIX6M, VVIX, SKEW...), `charts/{interval}` intraday, European (`european_indices/...`) and Australian
  (`au_indices`) index feeds, definitions `us_indices/definitions/all_indices.json`, factsheets `cdn.cboe.com/resources/indices/factsheet`.
- **Options chains**: `https://cdn.cboe.com/api/global/delayed_quotes/options/{SYM}.json` (`_{SYM}.json` for indices) - 15-min delayed, includes
  bid/ask/last, volume, open interest, IV and Greeks per contract. `utils/options/` builds smile, surface, term structure,
  implied forward, payoff diagrams, strategy library and a trade optimizer (`ww2.cboe.com/optionsinstitute`).
- **Futures** (CFE/VX): `delayed_quotes/symbol_book/futures-roots.json`, relative contracts VX1..VX12 mapped to EOD symbols
  (`UZF`..`UZZ` by month; AM series `TWLV1..9`), front month rolls the third Wednesday; settlements via
  `www.cboe.com/us/futures/market_statistics/settlement/csv?dt=...` and archive `cdn.cboe.com/resources/futures/archive`.
- Equity quote/historical/search; index constituents/documents.
- Stability: **undocumented CDN feeds**, stable for years but not contractually supported; delayed-data terms.

### 1.10 Nasdaq (`nasdaq/openbb_nasdaq`)

- `https://api.nasdaq.com/api/...` with browser-like Origin/Referer/Accept-Language and random User-Agent. Paths seen:
  `calendar/earnings?date=`, `calendar/splits`, `calendar/dividends`, `ipo/calendar?date=YYYY-MM`, `calendar/economicevents`,
  `quote/{sym}/info|summary|short-interest|historical`, `company/{sym}/company-profile|earnings-surprise|sec-filings`,
  `screener/stocks?download=true`, `funds/section/{sym}` (ETF), insider trades, institutional ownership, price targets,
  market movers, `market-info`; plus Nordic screener/bond yields/mortgage rates.
- Symbol directory from `https://www.nasdaqtrader.com/dynamic/SymDir` (`nasdaqtraded.txt`, `otherlisted.txt`): this one is a plain
  pipe-delimited official file (ETF flag, test-issue flag, financial status).
- There is **no "top retail" model** in this copy of the provider.
- Stability: **unofficial/scraped**, blocks cloud IPs, terms-of-use risk; the nasdaqtrader files are the only solid part.

### 1.11 TMX (`tmx/openbb_tmx`)

- Canadian market: `money.tmx.com` GraphQL (queries in `utils/gql.py`) through `curl_cffi` with Chrome TLS impersonation
  (`utils/curl_session.py`), TSX company JSON `tsx.com/json/company-directory`, ETF list on CloudFront, S&P/TSX index files at
  `tmxinfoservices.com/files/indices/sptsx`, CIRO designated-bond trades (`bondtradedata.ciro.ca`), options and screener.
- Stability: **fragile and anti-bot**; the impersonation dependency cannot be done with stdlib. Not relevant to Brazil.

### 1.12 Fama-French (`famafrench/openbb_famafrench`)

- Base `https://mba.tuck.dartmouth.edu/pages/faculty/ken.french/ftp/<name>_CSV.zip`; catalogue of about 300 datasets in
  `utils/constants.py` (US 3-factor/5-factor monthly/weekly/daily, MOM, ST/LT reversal, size/BE-ME/OP/INV sorts, 6/25/100
  portfolios, industry portfolios, breakpoints, **international**: Developed, Developed ex-US, Europe, Japan, Asia-Pacific ex-Japan,
  North America, **Emerging 5 factors + Emerging MOM**, country/regional portfolio returns).
- Parsing (`utils/helpers.py`): unzip first member, decode utf-8 then latin-1, `read_csv_file` splits the multi-table CSV (monthly block,
  annual block, value-weighted vs equal-weighted tables) using blank-line and header heuristics; missing markers `-99.99` and
  `-999` become null; international files use a fixed-width `.dat` reader. Stable, monthly updates with a lag of about 2 months.
  No Brazil-only series.

### 1.13 BLS (`bls/openbb_bls`)

- `series`: `https://api.bls.gov/publicAPI/v2/timeseries/data/` (POST; unregistered 25 series / 10 years / 25 req per day,
  registered 50 / 20 / 500). `search`: **offline** bundled catalogue of about 1.1M series in 14 survey families (no API call).
- News-release parsers (no key): CPI tables 1-7, relative importance, seasonal factors, supplemental XLSX
  (`bls.gov/cpi/tables/supplemental...`), CES analytical tables (`web/empsit/cesanatabN.xlsx`), employment situation summary,
  JOLTS tables/revisions, PPI detailed report, productivity, import/export prices, real earnings, plus chart packages and
  `bls.gov/schedule/{year}/{month}_sched.htm` release calendar.
- Stability: API **official**; release HTML/XLSX parsing **brittle** (layout changes).

### 1.14 EIA (`eia/openbb_us_eia`) - key required

- Open Data API v2 (`https://api.eia.gov/v2/<route>/data?api_key=..&frequency=..&data[0]=value&facets[..]`), page size 5000, a
  catalogue generator (`utils/generate_catalog.py`) and 240+ typed datasets: petroleum (stocks, imports/exports by area and country,
  refinery, prices, PAD district movements, crude quality, drilling), natural gas (weekly storage, prices, supply/disposition, LNG,
  reserves), coal, electricity (generation, retail sales, plants), **electricity grid hourly (EIA-930)**, nuclear outages,
  state electricity profiles, SEDS, total energy (MER), AEO/IEO projections, **international** data and **STEO** (`steo/data`).
- **Weekly Petroleum Status Report**: downloads `https://ir.eia.gov/wpsr/psw01.xls ... psw12.xls` (keyless binary XLS; needs
  pandas/xlrd in OpenBB). In stdlib the same series are available as API v2 weekly routes (`petroleum/sum/sndw`, `petroleum/stoc/wstk`,
  `natural-gas/stor/wkly`), so no XLS parser is needed.
- Stability: **official**; EIA keys are free and DEMO_KEY exists (PersonalBB already uses it for tests).

### 1.15 JODI (`jodi/openbb_jodi`)

- JODI-Oil: `https://www.jodidata.org/_resources/files/downloads/oil-data/world_Primary_CSV.zip` and `world_Secondary_CSV.zip` (monthly from
  2002; production, imports, exports, stocks, refinery intake, demand by product; units kb/d, kbbl, kl, kmt). JODI-Gas:
  `api.publisher.jodidata.org/web/files/gas` listing + files (monthly from 2009). Cached per product/flow partition and re-downloaded only
  when the publisher updates. Brazil reports to JODI. Stability: **official bulk files**, slow and large but simple CSV.

### 1.16 Deribit (`deribit/openbb_deribit`)

- Public REST `https://www.deribit.com/api/v2/public/*`, keyless: `get_instruments`, `get_book_summary_by_currency|instrument`,
  `ticker`, `get_order_book`, `get_last_trades_by_*`, `get_last_settlements_by_*`, `get_delivery_prices`, `get_index_price`,
  `get_index_chart_data`, `get_volatility_index_data` (**DVOL**), `get_historical_volatility`, `get_funding_rate_history`,
  `get_funding_chart_data`, `get_apr_history` (staking), `get_trade_volumes`, `get_block_rfq_trades`, `get_combos`, `get_expirations`,
  `get_announcements`. Options chains, futures curve (basis), plus option strategy builders. 429 means credits exhausted -> back off.
- Stability: **official public API**, JSON-RPC style GET, trivially stdlib-friendly (WebSocket helper not needed).

### 1.17 government_us (`government_us/openbb_government_us`) - three sub-providers, all keyless

- **Treasury**: TreasuryDirect `https://www.treasurydirect.gov/TA_WS/securities/search?...` (auctions, announcements, results back to
  1979), upcoming auctions and Treasury Bulletin PDO-1 (FiscalData `https://api.fiscaldata.treasury.gov/services/api/fiscal_service/`
  `v2/accounting/od/debt_to_penny`, Daily Treasury Statement all 9 tables incl. TGA), FedInvest end-of-day prices (`treasurydirect.gov/GA-FI/FedInvest/securityPriceDetail`,
  a form POST with Origin/Referer, fragile), USAspending awards/recipients (`api.usaspending.gov`).
- **Congress**: GovInfo bulk data, `unitedstates.github.io/congress` dataset, Voteview, congress.gov (bills, laws, amendments, committees, members, votes).
- **USDA**: FAS **PSD Online** (`apps.fas.usda.gov/psdonline/reportHandler.ashx?reportId=..&templateId=..&format=csv`, and
  `PSDOnlineApi/api/query/GetMultiCommodityAttributes`, `CompositeVisualization/GetCountries?regionCode=..&commodityCode=..`,
  circular PDFs and the next-release date endpoint), Weekly Weather and Crop Bulletin (ESMIS), and about 60 ERS data sets
  (`ers.usda.gov/data-products/...`: food prices, farm income, trade, dairy, feed grains, oil crops, sugar, rice, wheat...).
  The PSD endpoints are undocumented web-app handlers; semi-stable.

---------------------------------------------------------------------------------------------------------------------

## 2. What PersonalBB already has (from the four docs)

SEC EDGAR (filings in DOCS/ALRT/CN, statements in FIN, 13D/13G holders in HDS, EDGAR full-text for MNA in progress, company
list/CIK), FRED + ALFRED (SERIES, VINT, CAL release dates), Treasury yield curves nominal/TIPS/breakeven (CURVE US), ECB AAA/all
curve and FX matrix (CURVE EU, CROSS), BCB/SGS, Ipeadata, IBGE, Focus, DI1/Tesouro/futures, Copom/FOMC documents (CENB, WIRP,
CAL), World Bank/DBnomics/Eurostat/OECD/BIS/BLS/BEA/EIA/FiscalData/CFTC as SERIES/ECON/CALC prefixes (data layer only, no
dedicated screens), IMF WEO + `IMF:` series, IMF PortWatch (KRNS), OECD CLI cycle (ERA, CYCL), Cboe vol indices (HIVG), B3
options chains/Greeks/IV surface (OPT, IVS, OBT), short interest/lending (SI: B3 lending and FINRA - exact FINRA dataset **(verify)**),
NEFIN-USP and own factors (FACT, FCTR, NEFIN), CVM funds (FHLD, FFLOW, FIIM), Yahoo, Kraken, Hyperliquid, CoinGecko, AISStream/adsb.lol.
Planned or in progress (fincept-review/BACKLOG): Cboe US option chains and VX curve (#3, #4), SEC XBRL frames (#16), MNA scanner,
PRED, DEFI, central-bank rate sources (#11), ForexFactory/TradingView calendars, GLEIF/OpenFIGI.

Two corrections worth making in PersonalBB's own notes:
- BACKLOG row "HDS 13F/CVM" says "full 13F not free". 13F-HR information tables are free on EDGAR for all filings since mid-2013;
  OpenBB parses them with XML only (section 1.1).
- `COT` is already the Bloomberg-style quote table mnemonic in PersonalBB, so a CFTC Commitments of Traders screen needs another
  name (for example `CFTC`, `POS`).

---------------------------------------------------------------------------------------------------------------------

## 3. Cross-reference table: OpenBB model -> PersonalBB equivalent or GAP

Value = for a Brazil + global research terminal. Key: K = keyless, KEY = needs a free key (named). Effort for stdlib port.
"Covered" means the docs state it; "(verify)" means the docs are silent.

### SEC
| OpenBB model | PersonalBB equivalent | Gap value | Key | Effort | Notes |
|---|---|---|---|---|---|
| Form13FHR (+ 13F filer universe, InstitutionsSearch) | HDS shows only 13D/G >=5% and CVM FRE; BACKLOG says "full 13F not free" | **GAP, High** | K (SEC UA already in vault) | M | By manager (XML infotable) and reverse "who holds X" through the quarterly 13F data set zip + Range-read trick. Brazil angle: US institutions' positions in PBR, VALE, ITUB, EWZ, NU |
| InsiderTrading (Form 4) | INS "insider trades" is brapi/CVM-based (B3) per BACKLOG; US Form 4 **(verify)** | **GAP (US), High** | K | M | Per-filing XML, 9 rps limiter, code map A..Z, derivative table. ASK can use it for US ADR/names |
| NportDisclosure / NportFundMetrics / N-MFP | FHLD/FUNDS are CVM (BR funds only) | **GAP, Med** | K | M-L | US fund holdings by series id; lets you see EWZ/iShares/mutual-fund Brazil holdings and fund cash/leverage metrics; N-PORT XML is large |
| EquityFtd | none | GAP, Low-Med | K | S | Semi-monthly zips from `data.json`; pipe CSV; SI companion |
| SecBeneficialOwnership (DEF 14A table), ExecutiveCompensation, PayVersusPerformance, ManagementProfiles | HDS 13D/G; none of the proxy parsing | GAP, Low-Med | K | L | Needs HTML table scraping of proxies; AI summarisation (DOCS ✦) can cover much of it |
| FullTextSearch | MNA (EDGAR FTS, in progress) | covered/in progress | K | - | |
| CompanyFilings, Filing, HtmFile, Exhibit, SecAsFiledStatements | DOCS/CN/ALRT with as-filed viewer + hash stamp | covered; **PersonalBB ahead** | K | - | |
| BalanceSheet/IncomeStatement/CashFlow (+Growth), CompanyOverview, SegmentRevenue, CompareCompanyFacts | FIN (SEC), DESC, DCF, COMP | covered | K | - | OpenBB's `statement_schema` tag standardisation is a reference if FIN's US tag mapping is thin |
| XBRL frames (`utils/frames.py`) | fincept-review #16 queued, SCREEN is CVM-only | GAP (planned), Med | K | M | One call per fact for all filers -> US screener |
| RiskFactors, MD&A, LegalProceedings, Disclosures | DOCS + ✦ AI summary/ask | partial, Low | K | L | Item-section regex is in `utils/filing_sections.py` if wanted for ASK context |
| LatestFinancialReports, RssLitigation, SicSearch, SymbolMap, CikMap, EquitySearch | ALRT / search | covered or Low | K | S | |
| Adviser* (IAPD), SchemaFiles (taxonomies) | none | GAP, Low | K | M | skip |

### CFTC
| OpenBB model | PersonalBB equivalent | Gap value | Key | Effort | Notes |
|---|---|---|---|---|---|
| Cot (+CotSearch) | `CFTC:` series prefix; `report()` ready "for a COT screen" per BACKLOG | **GAP (screen), High** | K (token optional) | S | Data layer exists; build the screen |
| CotIndex / CotMovers / CotPositioning | none | **GAP, High** | K | S | Score = percentile of net position in its range; extremes 15/85; spec vs commercial split; include BRL, soy, sugar, coffee, corn, cattle, OJ for Brazil |
| SwapSummary/Trades/Valuation, OIS curves, PolicyPath | WIRP BR (DI1) and SWAP (B3 DI x pre) are ahead for BR | GAP for other CBs, Low-Med | K | L | DTCC zips 110 columns; BRL CDI OIS and USDBRL NDF points exist but DI1 and cupom are better; 366-day retention |
| FxForward*, FxImpliedVol, FxOptionTrades, CdsIndexTrades | none (`CROSS` fixings, no CDS - BACKLOG GMM says no free CDS) | GAP, Low-Med | K | L | CDX tape is the only free CDS-like feed seen; USDBRL NDF points |
| HistoricalFixings (30 overnight benchmarks) | fincept #11 (BoC, RBA, SNB...) queued; CDI/SOFR/ESTR present | partial, Low-Med | K | M | Prefer one official API per CB |

### Federal Reserve
| OpenBB model | PersonalBB equivalent | Gap value | Key | Effort | Notes |
|---|---|---|---|---|---|
| Sofr / EFFR / OBFR (NY Fed rates, with percentiles and volume) | WIRP US (EFFR+FOMC), SWAP (UST/SOFR); source **(verify)** | partial, Low-Med | K | S | NY Fed JSON gives 1st/25th/75th/99th percentiles and volume; adds tails to LIQ |
| RRP/repo operations, securities lending, swap lines | LIQ (liquidity) **(verify** what series) | **GAP, Med** | K | S-M | `markets.newyorkfed.org/api/rp/...` |
| CentralBankHoldings (SOMA) | none visible | **GAP, Med** | K | S-M | Treasury/agency/MBS holdings by CUSIP and as-of date |
| PrimaryDealerPositioning / Fails | none | GAP, Med | K | S | `pd/get/<series>.json` time series |
| TreasuryRates / YieldCurve (H.15) | CURVE US (Treasury.gov) | covered | K | - | |
| MoneyMeasures (H.6), generic FedData (DDP) | FRED series (M1/M2) | covered if key; DDP gives keyless | K | M | Value only as a no-key fallback |
| InflationExpectations (Philly SPF), regional nowcasts (GDPNow, Cleveland, NY Fed GSCPI/Nowcast, NFCI, ADS, UMich) | NOWC is IBC-Br only; INFL BR/US **(verify)** | GAP (presets), Med | FRED KEY for most, else K XLSX | S (FRED ids), M (scrape) | Many are FRED series (GDPNOW, NFCI, ADSBCI, STLFSI4, EMPIRE etc.); GSCPI and Cleveland are direct files |
| FomcDocuments, FOMC calendar, Beige Book | CENB/CAL FOMC | covered; Beige Book GAP, Low-Med | K | S | Beige Book fits ASK summarisation |
| FFIEC call reports, BHCPR, UBPR, peer groups, CountryExposure (US banks' claims on Brazil) | none | GAP, Low | K | L | US banks only; CountryExposure interesting but niche |
| MoneyMarketFunds, International portfolio investment (TIC) | none | GAP, Low | K | M | |

### FRED
| OpenBB model | PersonalBB equivalent | Gap value | Key | Effort | Notes |
|---|---|---|---|---|---|
| Series, Search, ALFRED vintages | SERIES, ECON search, VINT | covered; **PersonalBB ahead** (vintages) | KEY FRED | - | |
| ReleaseTable, FRED v2 bulk release observations | none | GAP, Low-Med | KEY FRED | S-M | One call per release |
| Regional (GeoFRED) | none | GAP, Low | KEY FRED | S | US states |
| HQM corporate spot/par curves, TIPS, ICE BofA indices, commercial paper, mortgage, SLOOS, UMich, SEP projections, regional manufacturing | CRED (credit spreads), CURVE US TIPS; rest reachable only by typing ids | GAP (curated presets), Low-Med | KEY FRED | S | HQM and SEP are the useful ones; ids are in `utils/*.csv` and `models/*` |
| CommoditySpotPrices, RetailPrices, CPI, PCE, NFP | MACRO/INFL/SERIES | covered | KEY FRED | - | |
| EconomicCalendar | CAL | covered | - | - | |

### IMF
| OpenBB model | PersonalBB equivalent | Gap value | Key | Effort | Notes |
|---|---|---|---|---|---|
| EconomicIndicators / AvailableIndicators / presentation tables | ECON (IMF WEO), `IMF:` series, DBN mirror | partial, Med | K | M | New SDMX 3.0 host `api.imf.org`; **verify PersonalBB's IMF connector is not on the legacy dataservices host** |
| DirectionOfTrade (IMTS) | Comex Stat (BR partners), UN Comtrade listed as future | **GAP, Med** | K | M | Bilateral trade for any country pair (Brazil-China, China-US) |
| BalanceOfPayments, ConsumerPriceIndex (COICOP, global) | BOP via DBN; INFL BR/US | GAP, Low-Med | K | M | |
| PortWatch ports/port volume | KRNS (ports, port calls) | covered | K | - | |
| PortWatch chokepoints, disruptions, sankey, container metrics, TradeNow | partial | GAP, Med | K | S-M | Hormuz/Suez/Panama relevant for Brazil commodity exports; same ArcGIS paging code as PortWatch ports |

### OECD
| OpenBB model | PersonalBB equivalent | Gap value | Key | Effort | Notes |
|---|---|---|---|---|---|
| CLI | `OECD:` prefix, ERA/CYCL use CLI phases | covered | K | - | |
| GDP real/nominal/forecast, CPI, unemployment, house price, share price, KEI rates | `OECD:` prefix (generic), BIS property prices | partial (presets), Low-Med | K | S | Reusable dataflow ids/keys listed in 1.6; OECD paced 3 s |

### ECB
| OpenBB model | PersonalBB equivalent | Gap value | Key | Effort | Notes |
|---|---|---|---|---|---|
| YieldCurve (spot/par/forward) | CURVE EU (AAA or all) | covered; par/forward maybe missing **(verify)** | K | S | |
| EuroShortTermRate, EcbInterestRates, MfiInterestRates, EXR, ref rates, economic indicators | `ECB:` series, CROSS ECB matrix | covered | K | - | |
| EligibleAssets, BalanceOfPayments, Calendar | none | GAP, Low | K | S | |

### FINRA
| OpenBB model | PersonalBB equivalent | Gap value | Key | Effort | Notes |
|---|---|---|---|---|---|
| EquityShortInterest (`consolidatedShortInterest`) | SI uses FINRA but probably the Reg SHO daily short-volume files (paid-data doc) **(verify)** | **GAP/partial, Med** | K | S | Semi-monthly shares short and days-to-cover for ADRs (PBR, VALE, ITUB, NU) |
| OTCAggregate (`weeklySummary` ATS/OTC) | none | GAP, Low-Med | K | S | Dark-pool/ATS weekly volume |
| BondPrices / BondHistorical / BondList (TRACE) | DEB is B3/ANBIMA/SND only | GAP, Med (Brazil USD corporates) | K | M-L | Needs XSRF handshake; fragile; Brazilian USD bonds trade in TRACE |
| EquityInfo/Search/List | n/a | skip | - | - | Morningstar scrape |

### Cboe
| OpenBB model | PersonalBB equivalent | Gap value | Key | Effort | Notes |
|---|---|---|---|---|---|
| IndexHistorical/Snapshots (VIX family, SKEW, VVIX) | HIVG (Cboe vol indices) | covered (verify breadth: VVIX, SKEW, VIX9D/3M/6M) | K | S | |
| OptionsChains (US, with IV/Greeks) | OPT/IVS/HIVG are B3-only | **GAP, Med-High** | K | M | fincept #3; same JSON for any optionable US ticker/ETF (EWZ, VALE, PBR, ADRs) |
| FuturesCurve / FuturesInstruments / FuturesSettlements (VX) | HIVG has no VX curve | **GAP, Med** | K | S | fincept #4 |
| Options utils (smile, surface, term structure, payoff, strategies, trade optimizer) | OPT payoff, IVS, OBT | PersonalBB equal or ahead (DU/252, B3 fees) | - | - | Strategy library is a template source for fincept #2 |
| EquityQuote/Search, Europe/AU indices, constituents/documents | W/WEI/MEMB | covered/Low | K | - | |

### Nasdaq
| OpenBB model | PersonalBB equivalent | Gap value | Key | Effort | Notes |
|---|---|---|---|---|---|
| Calendars: earnings, dividends, IPO, splits, economic | ERN (CVM + Finnhub), DVDCAL, CAL | partial; IPO/splits GAP Low | K (unofficial) | S | api.nasdaq.com blocks bots, terms risk; prefer Finnhub/SEC |
| Symbol directory (`nasdaqtrader`) | SEC tickers / Tiingo **(verify)** | GAP, Low-Med | K | S | Official flat files, ETF flag |
| Screener, movers, insider, institutional, price targets, ETF holdings, short interest | MOST, GEQS (in progress), INS, HDS | GAP/Low | K | S each | unofficial |
| Nordic (15 models) | none | skip | | | not relevant |

### TMX
All Canadian: **GAP, Low**, skip (curl_cffi impersonation, scraped GraphQL). Only the keyless S&P/TSX constituent files and CIRO
bond trades are plain downloads.

### Fama-French
| OpenBB model | PersonalBB equivalent | Gap value | Key | Effort | Notes |
|---|---|---|---|---|---|
| FamaFrenchFactors (US 3F/5F/MOM/reversals, Developed, Europe, Japan, Asia-Pac, Emerging 5F + MOM; D/W/M) | FACT/FCTR/NEFIN (Brazil factors **ahead for Brazil**); no global/US FF **(verify)** | **GAP, High-Med** | K | S | Benchmark Brazilian factor returns against Emerging/US factors; regress ADRs and international funds; unzip + multi-table CSV parser |
| Portfolios (ME, BE-ME, OP, INV, 6/25/100, industry), breakpoints, country/regional/international index returns | none | GAP, Low-Med | K | S-M | Same parser |

### BLS
| OpenBB model | PersonalBB equivalent | Gap value | Key | Effort | Notes |
|---|---|---|---|---|---|
| Series | `BLS:` prefix | covered | optional key | - | |
| Search (offline 1.1M catalogue) | ECON search covers BLS? **(verify)** | GAP, Low-Med | K | M | Catalogue is a huge bundle; only worth it if BLS ids are hard to find |
| News-release tables (CPI, CES, JOLTS, PPI, productivity, import prices), chart packages | INFL/MACRO via series | GAP, Low | K | M-L | HTML/XLSX layout dependent |
| Economic calendar (`bls.gov/schedule`) | CAL (FRED release dates, ET times) | covered | K | - | |

### EIA
| OpenBB model | PersonalBB equivalent | Gap value | Key | Effort | Notes |
|---|---|---|---|---|---|
| ShortTermEnergyOutlook | `EIA:` series ids only, no dashboard | **GAP, Med-High** | KEY EIA (free; BACKLOG says already supported) | S | Brent/WTI/HH forecast tables |
| PetroleumStatusReport (weekly stocks, refinery utilisation, imports by country, Cushing) | none | **GAP, Med-High** | KEY EIA | S-M | Use API v2, skip XLS |
| Natural gas weekly storage, prices, LNG | none | GAP, Med | KEY EIA | S | |
| International (country production/consumption incl. Brazil), crude oil imports by country | none | GAP, Med | KEY EIA | S | |
| Electricity grid EIA-930, nuclear outages, coal, SEDS, AEO/IEO, 200+ datasets | none | GAP, Low | KEY EIA | M | A generic route browser could cover the long tail |

### JODI
| OpenBB model | PersonalBB equivalent | Gap value | Key | Effort | Notes |
|---|---|---|---|---|---|
| oil/gas production, demand, imports, exports, stocks, balances by country | none (GLCO is prices) | GAP, Med-Low | K | M | Brazil production/exports/stocks monthly; large zip, stream with csv |

### Deribit
| OpenBB model | PersonalBB equivalent | Gap value | Key | Effort | Notes |
|---|---|---|---|---|---|
| Options chains, DVOL volatility index, funding history, futures curve, index, trades, expirations | CRYPTO (Kraken, CoinGecko, Hyperliquid), no crypto options | GAP, Low-Med | K | S-M | Official keyless; DVOL and funding/basis are the high-signal parts |

### government_us
| OpenBB model | PersonalBB equivalent | Gap value | Key | Effort | Notes |
|---|---|---|---|---|---|
| USDA PSD (commodity supply/demand by country) | none (GLCO prices only) | **GAP, High for Brazil** | K | M | Soy, corn, coffee, sugar, cotton, beef, OJ, wheat: production, exports, ending stocks by country, monthly WASDE vintages |
| USDA ERS datasets, weather bulletin | none | GAP, Low | K | M | |
| Treasury auction results / upcoming auctions | none visible; `FISCAL:` prefix generic | **GAP, Med** | K | S | TA_WS JSON (bid-to-cover, tail, indirect/direct/dealer) |
| Debt to penny, DTS (TGA) | `FISCAL:` series (verify datasets), LIQ | partial | K | S | TGA cash balance is a liquidity driver |
| FedInvest prices, USAspending, Congress (15 models) | none | GAP, Low | K | M | Skip; Congress/USAspending not related to Brazil research |

---------------------------------------------------------------------------------------------------------------------

## 4. Ranked top-15 gaps (value x effort, free + official first)

| # | Gap | OpenBB source | Value | Key | Effort | Why / how |
|---|---|---|---|---|---|---|
| 1 | SEC 13F holdings: by manager and "who holds this ticker" | sec `parse_13f.py`, `helpers._fetch_13f_filers` | High | K | M | Fixes the "13F not free" note; stdlib XML plus zip Range reads; feeds HDS for ADRs and US names |
| 2 | SEC Form 4 insider trades (US) | sec `form4.py`, `insider_trading.py` | High | K | M | Per-filing XML, code map, derivative rows; global 9 rps limiter |
| 3 | CFTC COT screen with positioning index and movers | cftc `cot.py`, `cot_index.py`, `cot_movers.py`, `cot_markets.py` | High | K | S | Data layer already exists (`CFTC:`); score = percentile of net position; add BRL, soy, sugar, coffee, corn, cattle, OJ; new mnemonic (not COT) |
| 4 | USDA PSD supply/demand by country | government_us `usda/psd_*` | High (Brazil) | K | M | Brazil is the swing exporter in soy, coffee, sugar, OJ, beef; undocumented handlers, so cache and canary-test |
| 5 | Fama-French factors (US, Developed, Emerging, 5F, MOM, reversals) for FACT/FCTR | famafrench | High-Med | K | S | Zip + multi-table CSV; `-99.99`/`-999` = missing; benchmark vs NEFIN-USP |
| 6 | EIA dashboard: STEO, weekly petroleum, gas storage, Brazil international | eia `short_term_energy_outlook.py`, `petroleum_status_report.py`, API v2 | Med-High | EIA key | S-M | Key already in vault; use API v2 not the XLS files; Petrobras/Vale/ethanol context |
| 7 | US option chains (IV, Greeks, OI) and VX futures curve | cboe `options_chains.py`, `futures_curve.py`, `vix.py` | Med-High | K | M / S | Already queued as fincept #3/#4; EWZ/VALE/PBR options and vol term structure |
| 8 | NY Fed markets: SOFR percentiles, RRP/repo, SOMA holdings, primary dealers | federal_reserve `ny_fed_api.py` | Med | K | S-M | Strengthens LIQ and WIRP US; official JSON |
| 9 | Treasury auctions + TGA/DTS | government_us treasury | Med | K | S | TreasuryDirect TA_WS and FiscalData; auctions calendar into CAL |
| 10 | IMF SDMX 3.0: direction of trade, BOP, CPI by component; PortWatch chokepoints and disruptions | imf | Med | K | M | Bilateral trade for any pair; check PersonalBB's IMF host; chokepoints reuse KRNS ArcGIS paging |
| 11 | FINRA consolidated short interest (+ ATS/OTC weekly) for Brazilian ADRs | finra `equity_short_interest.py`, `otc_aggregate.py` | Med | K | S | POST JSON paging 5000, `record-total` header; confirm what SI uses today |
| 12 | Fed regional/nowcast pack (GDPNow, GSCPI, NFCI, Cleveland nowcast, ADS, SEP, Empire/Philly) | federal_reserve regional, fred | Med | FRED key / K | S-M | Prefer FRED ids; scrape only GSCPI/Cleveland |
| 13 | SEC N-PORT/N-MFP fund holdings | sec `nport_*`, `nmfp.py` | Med | K | M-L | Who owns Brazil via US funds; large XML |
| 14 | FINRA TRACE for Brazilian USD corporate/sovereign bonds | finra `trace.py`, `client.py` | Med | K | M-L | Fills DEB gap for USD bonds; XSRF handshake is fragile |
| 15 | JODI oil/gas country data and Deribit DVOL/funding | jodi, deribit | Med-Low | K | M / S | Monthly Brazil oil balance; crypto vol/basis |

Runners-up: SEC FTD (S), XBRL frames US screener (M, already queued), OECD/ECB/FRED curated presets (S), ECB par/forward
curve (S), proxy-statement parsing (L), DTCC BRL NDF/OIS (L), nasdaqtrader symbol directory (S), Beige Book (S), CB fixings (M).
Skip: TMX (anti-bot, Canada), Nasdaq `api.nasdaq.com` scrape, Congress/USAspending, ERS long tail, FFIEC.

---------------------------------------------------------------------------------------------------------------------

## 5. Where PersonalBB is already ahead of OpenBB (from the docs)

- Brazil and rates: CVM filings/statements, B3 quotes/futures/options with DU/252 Greeks, DI1 curve, Copom path from the curve,
  Focus, Tesouro pricing validated to the cent, debentures, FIIs, CVM funds. OpenBB has no BCB/CVM/B3/Focus/IBGE/Ipeadata provider
  (its only Brazil touches are the BRL/CDI OIS and the BUS/252 calendar inside the CFTC provider, plus a CDI fixing from SGS).
- Brazil factor research: NEFIN-USP factors, point-in-time share counts, VALUE/EP factors, event study with t/Patell/BMP tests.
- Data integrity: as-filed document viewer with hash/stamp and "source changed" flag, vintages (ALFRED plus local capture for
  SGS/Ipeadata/IMF), reproducible SNAP exports, source/as-of labelling, FactSet memory-only licence handling.
- Infrastructure: single-flight fetches, retries, per-source circuit breakers, cache size limit, nightly canary against live sources,
  SQLite backups. OpenBB has per-provider limiters and caches but no breakers or canaries.
- Product layer: command line, panels, workspaces, ASK with sources, alerts, LEDGER/PERF/RISK/ATTR, DCF with reverse DCF. OpenBB
  providers return typed rows only; the screens live in a separate product.
- Macro breadth: DBnomics (about 90 providers) as SERIES/CALC already covers IMF/OECD/Eurostat/BIS/ILO mirrors that OpenBB wires one
  by one; CALC/formula workbench has no OpenBB counterpart.
- Options: B3 chains, IV surface, OBT on real premiums, HIVG history. OpenBB's Cboe options utils are generic US-market tools.

---------------------------------------------------------------------------------------------------------------------

## 6. Porting notes for a stdlib-only worker

1. **SEC**: one process-wide limiter at 9 req/s for all sec.gov and data.sec.gov hosts; send a real User-Agent (the existing
   `SEC_USER_AGENT`); the `Host` header is not required with urllib; treat "Traffic Limit" in a 200 body as a ban signal and trip
   the circuit breaker; decode text as latin-1 for some `.txt` and cik-lookup files; strip namespaces with a regex before
   `xml.etree` for 13F (`ns1:`, `n1:`), and clean `&`, backslashes and "/s/ " in Form 4 XML.
2. **Big zips** (13F data sets, N-PORT data set, FTD): use `urllib.request` with `Range: bytes=-65536` to read the central directory,
   then fetch one member and `zlib.decompress(raw, -15)`; saves tens of MB per call. Cache per quarter in the raw cache.
3. **Socrata (CFTC)**: build `$where`, `$order`, `$limit`; escape `+` as `%2B` and `&` as `%26` in contract codes; optional `$$app_token`.
4. **FINRA Query API**: POST JSON, page 5000 rows, read `record-total`; 204 means no rows. Skip TRACE until a canary proves the XSRF flow.
5. **Fama-French / JODI**: `zipfile` + `csv`; multi-table CSV parsing is a line scanner (blank line + header-row detection);
   treat `-99.99`/`-999` as missing; stream JODI rows instead of loading the whole file.
6. **XLS vs XLSX**: stdlib cannot read binary `.xls` (EIA `psw*.xls`, some Fed files). XLSX (BLS, Fed regional) is `zipfile` + XML
   (about 100 lines). Prefer API routes (EIA v2, FRED) over spreadsheets wherever they exist.
7. **Fragility tiers for the canary**: A (official, stable): SEC, CFTC COT, FRED, IMF SDMX, OECD, ECB, EIA, Deribit, Fama-French,
   FINRA Query API, NY Fed, TreasuryDirect/FiscalData. B (undocumented but stable): Cboe CDN, PortWatch ArcGIS, USDA PSD handlers,
   JODI files, Fed DDP package hashes. C (scraped or anti-bot, avoid or isolate): api.nasdaq.com, TMX, FINRA TRACE and Morningstar
   lookups, regional Fed file URLs, BLS release HTML, DTCC search endpoint, FedInvest form.
8. **Licensing/terms**: Cboe delayed JSON and Nasdaq API are personal-use grey areas; the rest above are public-domain or open
   government data. OpenBB code is AGPL/MIT-mixed in its own repo, but only endpoints and formulas are described here, nothing is copied.

## 7. Caveats and things I did not verify

- PersonalBB code was not read: every "covered", "partial" and "(verify)" above is inferred from the four docs.
- I read endpoint URLs and parsing logic from code only; no upstream was called, so current liveness of any endpoint is unconfirmed
  (the IMF host change and the FINRA/Cboe/USDA endpoints deserve a quick live check before building).
- The TMX provider and the Nasdaq Nordic models were only skimmed (not relevant here). Nasdaq "top retail" is not present in this copy.
- Counts of fetchers are from file listings and `__init__.py`, not from running the provider.
