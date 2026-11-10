# OpenBB ODP 5.0.0: router extensions and analytics, versus PersonalBB

Slice: `openbb_platform/extensions/*` (commodity, crypto, currency, derivatives, econometrics, economy, equity, etf,
fixedincome, index, news, quantitative, technical) plus `obbject_extensions/charting`. Read-only research; nothing from
the OpenBB tree was executed or imported. The only code I ran is my own text-parsing helper scripts in this scratchpad
(regex over `__init__.py` files to map model -> provider).

## 0. Scope, method, caveats (read first)

- Source read: `C:\Users\hypir\Desktop\TerminalSources\OpenBB-ODP\openbb_platform\...`. For PersonalBB I read ONLY
  `repo\README.md` (125 functions) and `repo\BACKLOG.md`. Everything I say about PersonalBB is from those two files.
  In particular the README/BACKLOG name only SMA, EMA, Bollinger, RSI, MACD (BACKLOG P0 #3) and the Fibonacci drawing tool
  (#16) as chart studies. Whether CHART has ATR/ADX/Stoch/etc. is **unverified**; I treat them as "not documented".
- `core/openbb/assets/reference.json` and `core/openbb/package/` are empty stubs in this checkout (the static command
  reference is generated at build time). The command inventory therefore comes from `@router.command` decorators and the
  `include_router` tree, and the provider backing from the `fetcher_dict` of every provider package in `providers/`.
- **Important structural finding:** ODP 5.0.0 (`openbb_platform/pyproject.toml`) bundles only official/free/keyless-style
  providers: bls, cboe, cftc, deribit, ecb, eia, famafrench, federal_reserve, finra, fred, government_us, imf, jodi,
  nasdaq, oecd, sec, tmx. There is no yfinance/fmp/intrinio/polygon/tiingo/benzinga/biztoc. Consequence: **51 of the 175
  model-backed router commands have no provider in this tree** ("slot only": the router declares the command and its
  standard schema, but nothing implements it here; the docstring examples still mention fmp/yfinance/intrinio, which
  live outside this checkout). I mark those "none (slot only)" below.
- 3 command families are not routed through providers at all: `technical`, `quantitative`, `econometrics` are pure
  POST functions over a caller-supplied `data` table (see section 2).
- `pandas_ta`, `statsmodels`, `scipy`, `linearmodels`, `arch` are external libraries not in the tree. Where a command only
  delegates to them I say "delegates to X (algorithm not read here)". I read the actual algorithm only where OpenBB wrote
  it itself (listed in section 2).
- Effort scale for a stdlib-only port (`math`/`statistics`, no numpy): **S** = under a day, plain loops;
  **M** = 1-3 days, needs a small linear-algebra routine and/or a distribution function (incomplete gamma/beta) or
  table; **L** = more than 3 days (eigen-decomposition, non-linear optimisation, big critical-value tables).
- Value scale is for a Brazil + global research terminal, judged only from the PersonalBB docs above.

### Counts
| Extension | Commands (decorators) | Notes |
|---|---|---|
| equity | 70 | calendar 5, compare 3, darkpool 1, discovery 10, estimates 8, fundamental 25, ownership 6, price 4, shorts 3, top-level 5 |
| economy | 42 | top-level 26, gdp 3, shipping 4, survey 9 |
| fixedincome | 25 | rate 10, spreads 3, government 6, corporate 4, top-level 2 |
| etf | 9 | |
| derivatives | 8 | futures 4, options 4 (one is `surface`, a pure-compute POST) |
| commodity | 7 | |
| index | 7 | incl. `price.historical` |
| currency | 4 | incl. `price.historical` |
| crypto | 2 | incl. `price.historical` |
| news | 2 provider commands + 3 RSS commands | `world`, `company`; `rss`, `rss_providers`, `rss_feeds` |
| technical | 59 | overlays 15, oscillators 10, trend 5, volume 4, volatility 4, structure 3, stats 6, signals 6, multi 6 (incl. RRG) |
| quantitative | 23 | metrics 4, rolling 7, stats 6, performance 3, factors 1, risk_decomposition 1, attribution 1 |
| econometrics | 21 | tools 2, regression 2, diagnostics 5, time series 6, panel 6 |

For orientation on the providers other agents cover: federal_reserve has 156 models, government_us 92 (USDA, Treasury,
Congress, USAspending), deribit 25, cftc 19, jodi 13, famafrench 6, eia 3, finra 8, cboe 13.

## 1. Command inventory per router (provider backing from `fetcher_dict`)

Python path is `obb.<prefix>.<command>`; REST mirrors it (`/equity/fundamental/ratios`). Every model-backed command takes
`provider=` plus the standard params of its model plus provider-specific extras. Rows with a "none (slot only)" provider
are declared but unimplemented in this tree.

#### `obb.commodity.*`

| Command | Standard model | Providers in this checkout |
|---|---|---|
| `petroleum_status_report` | PetroleumStatusReport | eia |
| `short_term_energy_outlook` | ShortTermEnergyOutlook | eia |
| `psd_data` | CommodityPsdData | government_us |
| `psd_report` | CommodityPsdReport | government_us |
| `weather_bulletins` | WeatherBulletin | government_us |
| `weather_bulletins_download` | WeatherBulletinDownload | government_us |

#### `obb.commodity.price.*`

| Command | Standard model | Providers in this checkout |
|---|---|---|
| `spot` | CommoditySpotPrices | fred |

#### `obb.crypto.*`

| Command | Standard model | Providers in this checkout |
|---|---|---|
| `search` | CryptoSearch | **none (slot only)** |

#### `obb.crypto.price.*`

| Command | Standard model | Providers in this checkout |
|---|---|---|
| `historical` | CryptoHistorical | nasdaq |

#### `obb.currency.*`

| Command | Standard model | Providers in this checkout |
|---|---|---|
| `search` | CurrencyPairs | **none (slot only)** |
| `reference_rates` | CurrencyReferenceRates | ecb |
| `snapshots` | CurrencySnapshots | **none (slot only)** |

#### `obb.currency.price.*`

| Command | Standard model | Providers in this checkout |
|---|---|---|
| `historical` | CurrencyHistorical | ecb, tmx |

#### `obb.derivatives.*`

| Command | Standard model | Providers in this checkout |
|---|---|---|

#### `obb.derivatives.futures.*`

| Command | Standard model | Providers in this checkout |
|---|---|---|
| `historical` | FuturesHistorical | deribit, tmx |
| `curve` | FuturesCurve | cboe, deribit |
| `instruments` | FuturesInstruments | cboe, deribit, tmx |
| `info` | FuturesInfo | deribit |

#### `obb.derivatives.options.*`

| Command | Standard model | Providers in this checkout |
|---|---|---|
| `chains` | OptionsChains | cboe, deribit, nasdaq, tmx |
| `surface` | (no model; POST analytic over supplied data) | - |
| `unusual` | OptionsUnusual | **none (slot only)** |
| `snapshots` | OptionsSnapshots | **none (slot only)** |

#### `obb.economy.*`

| Command | Standard model | Providers in this checkout |
|---|---|---|
| `calendar` | EconomicCalendar | bls, ecb, fred, nasdaq |
| `cpi` | ConsumerPriceIndex | fred, imf, oecd |
| `risk_premium` | RiskPremium | **none (slot only)** |
| `balance_of_payments` | BalanceOfPayments | ecb, fred, imf, oecd |
| `fred_search` | FredSearch | fred |
| `fred_series` | FredSeries | fred |
| `fred_release_table` | FredReleaseTable | fred |
| `money_measures` | MoneyMeasures | federal_reserve |
| `unemployment` | Unemployment | oecd |
| `composite_leading_indicator` | CompositeLeadingIndicator | oecd |
| `fred_regional` | FredRegional | fred |
| `country_profile` | CountryProfile | **none (slot only)** |
| `available_indicators` | AvailableIndicators | ecb, imf, oecd |
| `indicators` | EconomicIndicators | ecb, imf, oecd |
| `central_bank_holdings` | CentralBankHoldings | federal_reserve |
| `share_price_index` | SharePriceIndex | oecd |
| `house_price_index` | HousePriceIndex | oecd |
| `interest_rates` | CountryInterestRates | oecd |
| `retail_prices` | RetailPrices | fred |
| `primary_dealer_positioning` | PrimaryDealerPositioning | federal_reserve |
| `pce` | PersonalConsumptionExpenditures | fred |
| `export_destinations` | ExportDestinations | **none (slot only)** |
| `primary_dealer_fails` | PrimaryDealerFails | federal_reserve |
| `direction_of_trade` | DirectionOfTrade | imf |
| `fomc_documents` | FomcDocuments | federal_reserve |
| `total_factor_productivity` | TotalFactorProductivity | **none (slot only)** |

#### `obb.economy.gdp.*`

| Command | Standard model | Providers in this checkout |
|---|---|---|
| `forecast` | GdpForecast | oecd |
| `nominal` | GdpNominal | oecd |
| `real` | GdpReal | oecd |

#### `obb.economy.shipping.*`

| Command | Standard model | Providers in this checkout |
|---|---|---|
| `port_info` | PortInfo | imf |
| `port_volume` | PortVolume | imf |
| `chokepoint_info` | MaritimeChokePointInfo | imf |
| `chokepoint_volume` | MaritimeChokePointVolume | imf |

#### `obb.economy.survey.*`

| Command | Standard model | Providers in this checkout |
|---|---|---|
| `bls_series` | BlsSeries | bls |
| `bls_search` | BlsSearch | bls |
| `sloos` | SeniorLoanOfficerSurvey | fred |
| `university_of_michigan` | UniversityOfMichigan | fred |
| `economic_conditions_chicago` | SurveyOfEconomicConditionsChicago | fred |
| `manufacturing_outlook_texas` | ManufacturingOutlookTexas | fred |
| `manufacturing_outlook_ny` | ManufacturingOutlookNY | fred |
| `nonfarm_payrolls` | NonFarmPayrolls | fred |
| `inflation_expectations` | InflationExpectations | federal_reserve |

#### `obb.equity.calendar.*`

| Command | Standard model | Providers in this checkout |
|---|---|---|
| `ipo` | CalendarIpo | nasdaq |
| `dividend` | CalendarDividend | nasdaq |
| `splits` | CalendarSplits | nasdaq |
| `events` | CalendarEvents | **none (slot only)** |
| `earnings` | CalendarEarnings | nasdaq, tmx |

#### `obb.equity.compare.*`

| Command | Standard model | Providers in this checkout |
|---|---|---|
| `peers` | EquityPeers | **none (slot only)** |
| `groups` | CompareGroups | **none (slot only)** |
| `company_facts` | CompareCompanyFacts | sec |

#### `obb.equity.darkpool.*`

| Command | Standard model | Providers in this checkout |
|---|---|---|
| `otc` | OTCAggregate | finra |

#### `obb.equity.discovery.*`

| Command | Standard model | Providers in this checkout |
|---|---|---|
| `gainers` | EquityGainers | tmx |
| `losers` | EquityLosers | **none (slot only)** |
| `active` | EquityActive | **none (slot only)** |
| `undervalued_large_caps` | EquityUndervaluedLargeCaps | **none (slot only)** |
| `undervalued_growth` | EquityUndervaluedGrowth | **none (slot only)** |
| `aggressive_small_caps` | EquityAggressiveSmallCaps | **none (slot only)** |
| `growth_tech` | GrowthTechEquities | **none (slot only)** |
| `top_retail` | TopRetail | **none (slot only)** |
| `filings` | DiscoveryFilings | **none (slot only)** |
| `latest_financial_reports` | LatestFinancialReports | sec |

#### `obb.equity.*`

| Command | Standard model | Providers in this checkout |
|---|---|---|
| `search` | EquitySearch | cboe, finra, nasdaq, sec, tmx |
| `screener` | EquityScreener | nasdaq, tmx |
| `profile` | EquityInfo | finra, nasdaq, tmx |
| `market_snapshots` | MarketSnapshots | **none (slot only)** |
| `historical_market_cap` | HistoricalMarketCap | **none (slot only)** |

#### `obb.equity.estimates.*`

| Command | Standard model | Providers in this checkout |
|---|---|---|
| `price_target` | PriceTarget | nasdaq |
| `historical` | AnalystEstimates | **none (slot only)** |
| `consensus` | PriceTargetConsensus | nasdaq, tmx |
| `analyst_search` | AnalystSearch | **none (slot only)** |
| `forward_sales` | ForwardSalesEstimates | **none (slot only)** |
| `forward_ebitda` | ForwardEbitdaEstimates | **none (slot only)** |
| `forward_eps` | ForwardEpsEstimates | **none (slot only)** |
| `forward_pe` | ForwardPeEstimates | **none (slot only)** |

#### `obb.equity.fundamental.*`

| Command | Standard model | Providers in this checkout |
|---|---|---|
| `balance` | BalanceSheet | nasdaq, sec, tmx |
| `balance_growth` | BalanceSheetGrowth | sec |
| `cash` | CashFlowStatement | nasdaq, sec, tmx |
| `reported_financials` | ReportedFinancials | **none (slot only)** |
| `cash_growth` | CashFlowStatementGrowth | sec |
| `dividends` | HistoricalDividends | nasdaq, tmx |
| `historical_eps` | HistoricalEps | nasdaq |
| `employee_count` | HistoricalEmployees | **none (slot only)** |
| `search_attributes` | SearchAttributes | **none (slot only)** |
| `latest_attributes` | LatestAttributes | **none (slot only)** |
| `historical_attributes` | HistoricalAttributes | **none (slot only)** |
| `income` | IncomeStatement | nasdaq, sec, tmx |
| `income_growth` | IncomeStatementGrowth | sec |
| `metrics` | KeyMetrics | **none (slot only)** |
| `management` | KeyExecutives | **none (slot only)** |
| `management_compensation` | ExecutiveCompensation | **none (slot only)** |
| `ratios` | FinancialRatios | nasdaq |
| `revenue_per_geography` | RevenueGeographic | **none (slot only)** |
| `revenue_per_segment` | RevenueBusinessLine | **none (slot only)** |
| `filings` | CompanyFilings | nasdaq, sec, tmx |
| `historical_splits` | HistoricalSplits | tmx |
| `transcript` | EarningsCallTranscript | **none (slot only)** |
| `trailing_dividend_yield` | TrailingDividendYield | **none (slot only)** |
| `management_discussion_analysis` | ManagementDiscussionAnalysis | sec |
| `esg_score` | EsgScore | **none (slot only)** |

#### `obb.equity.ownership.*`

| Command | Standard model | Providers in this checkout |
|---|---|---|
| `major_holders` | EquityOwnership | **none (slot only)** |
| `institutional` | InstitutionalOwnership | nasdaq |
| `insider_trading` | InsiderTrading | nasdaq, sec, tmx |
| `share_statistics` | ShareStatistics | **none (slot only)** |
| `form_13f` | Form13FHR | sec |
| `government_trades` | GovernmentTrades | **none (slot only)** |

#### `obb.equity.price.*`

| Command | Standard model | Providers in this checkout |
|---|---|---|
| `quote` | EquityQuote | cboe, nasdaq, tmx |
| `nbbo` | EquityNBBO | **none (slot only)** |
| `historical` | EquityHistorical | cboe, nasdaq, tmx |
| `performance` | PricePerformance | **none (slot only)** |

#### `obb.equity.shorts.*`

| Command | Standard model | Providers in this checkout |
|---|---|---|
| `fails_to_deliver` | EquityFTD | sec |
| `short_volume` | ShortVolume | **none (slot only)** |
| `short_interest` | EquityShortInterest | finra, nasdaq |

#### `obb.etf.*`

| Command | Standard model | Providers in this checkout |
|---|---|---|
| `search` | EtfSearch | nasdaq, tmx |
| `historical` | EtfHistorical | nasdaq, tmx |
| `info` | EtfInfo | nasdaq, tmx |
| `sectors` | EtfSectors | tmx |
| `countries` | EtfCountries | tmx |
| `price_performance` | EtfPricePerformance | **none (slot only)** |
| `holdings` | EtfHoldings | nasdaq, tmx |
| `nport_disclosure` | NportDisclosure | sec |
| `equity_exposure` | EtfEquityExposure | nasdaq |

#### `obb.fixedincome.corporate.*`

| Command | Standard model | Providers in this checkout |
|---|---|---|
| `hqm` | HighQualityMarketCorporateBond | fred |
| `spot_rates` | SpotRate | fred |
| `commercial_paper` | CommercialPaper | fred |
| `bond_prices` | BondPrices | finra, tmx |

#### `obb.fixedincome.*`

| Command | Standard model | Providers in this checkout |
|---|---|---|
| `bond_indices` | BondIndices | fred |
| `mortgage_indices` | MortgageIndices | fred |

#### `obb.fixedincome.government.*`

| Command | Standard model | Providers in this checkout |
|---|---|---|
| `yield_curve` | YieldCurve | ecb, federal_reserve, fred |
| `treasury_rates` | TreasuryRates | federal_reserve |
| `treasury_auctions` | TreasuryAuctions | government_us |
| `treasury_prices` | TreasuryPrices | government_us, tmx |
| `tips_yields` | TipsYields | fred |
| `svensson_yield_curve` | SvenssonYieldCurve | **none (slot only)** |

#### `obb.fixedincome.rate.*`

| Command | Standard model | Providers in this checkout |
|---|---|---|
| `ameribor` | Ameribor | fred |
| `sonia` | SONIA | fred |
| `sofr` | SOFR | federal_reserve, fred |
| `iorb` | IORB | fred |
| `effr` | FederalFundsRate | federal_reserve, fred |
| `effr_forecast` | PROJECTIONS | fred |
| `estr` | EuroShortTermRate | ecb, fred |
| `ecb` | EuropeanCentralBankInterestRates | fred |
| `dpcredit` | DiscountWindowPrimaryCreditRate | fred |
| `overnight_bank_funding` | OvernightBankFundingRate | federal_reserve, fred |

#### `obb.fixedincome.spreads.*`

| Command | Standard model | Providers in this checkout |
|---|---|---|
| `tcm` | TreasuryConstantMaturity | fred |
| `tcm_effr` | SelectedTreasuryConstantMaturity | fred |
| `treasury_effr` | SelectedTreasuryBill | fred |

#### `obb.index.*`

| Command | Standard model | Providers in this checkout |
|---|---|---|
| `constituents` | IndexConstituents | cboe, tmx |
| `snapshots` | IndexSnapshots | cboe, nasdaq, tmx |
| `available` | AvailableIndices | cboe, tmx |
| `search` | IndexSearch | cboe, nasdaq |
| `sp500_multiples` | SP500Multiples | **none (slot only)** |
| `sectors` | IndexSectors | tmx |

#### `obb.index.price.*`

| Command | Standard model | Providers in this checkout |
|---|---|---|
| `historical` | IndexHistorical | cboe, nasdaq, tmx |

#### `obb.news.*`

| Command | Standard model | Providers in this checkout |
|---|---|---|
| `world` | WorldNews | **none (slot only)** |
| `company` | CompanyNews | nasdaq, tmx |

#### `obb.news.*` RSS layer (not provider-backed)

| Command | What it is |
|---|---|
| `rss` | GET. Params `outlet` (provider group), `source` (feed key), `limit`, `fetch_body`. Returns title/date/author/url/excerpt/body (markdown). Feeds sorted newest first; optionally fetches each article URL and extracts the body. |
| `rss_providers` | lists outlets (axios, bbc, benzinga, cbc, drudge, fortune, fox, globenewswire, google_news, yahoo_finance, pr_newswire, wired, brutalist_*, custom) |
| `rss_feeds` | lists feeds for an outlet |

`registry.py` (1163 lines) holds a curated feed table plus generated families: PR Newswire by region x category (regions
include `br`, `mx`, `jp`, `kr`, `apac`...), GlobeNewswire by industry code (~190 ICB-style industries) and subject. Users
add or override feeds via `[news.rss_feeds]` in `openbb.toml` (`_user_feed_entries`, `_should_merge_defaults`).
`parser.py` (403 lines): per-site extraction rules, JSON-LD field lookup, "looks clean" heuristic, HTML to markdown,
paywall fallback (summary + "Read the full story at the source" link). `world`/`company` (WorldNews/CompanyNews) are the
provider-backed ones: company news has nasdaq and tmx; world news has no provider here.

#### `obb.technical.*` (59 POST endpoints; full list in section 2.1)
#### `obb.quantitative.*` (23; section 2.2)
#### `obb.econometrics.*` (21; section 2.3)

### 1.1 Observations on the inventory
- Provider multiplicity in this tree: the same command usually has 1-4 providers (OptionsChains: cboe, deribit, nasdaq,
  tmx; EquityHistorical: cboe, nasdaq, tmx; YieldCurve: ecb, federal_reserve, fred; BalanceOfPayments: ecb, fred, imf,
  oecd; EconomicCalendar: bls, ecb, fred, nasdaq; EconomicIndicators: ecb, imf, oecd; FuturesCurve: cboe, deribit).
  There is no Brazil provider anywhere in ODP (no B3, CVM, BCB, IBGE).
- Equity fundamentals here come from nasdaq/sec/tmx only (income/balance/cash: nasdaq, sec, tmx; growth variants: sec only;
  ratios: nasdaq; filings: nasdaq, sec, tmx; MD&A: sec; Form 13F-HR: sec; compare.company_facts: sec; latest financial
  reports: sec).
- Estimates are thin: price_target (nasdaq), consensus (nasdaq, tmx), and every `forward_*` plus `analyst_search` and
  `historical` are slot-only.
- Discovery: only `gainers` (tmx) has a provider; losers/active/undervalued_*/aggressive_small_caps/growth_tech/
  top_retail/filings are slot-only (they are the Yahoo Finance screeners in the full OpenBB distribution).
- All non-technical extensions except `derivatives.options.surface` and the RSS commands contain no computation; every
  `*_views.py` is only a Plotly chart plugin for the openbb-charting extension.


## 2. Analytics deep-dive

All three analytic extensions share one design: each command is `POST` taking `data: list[Data]` (a table the caller
already fetched, e.g. `obb.equity.price.historical(...).results`), plus `index` (default `date`) and `target` (default
`close`) and typed, bounded params (`PositiveInt`, `Literal[...]`). They never fetch data. Output is a list of typed rows
with a `__category__` and `__output_columns__` attribute (this is what feeds the catalogue endpoint, section 4).

### 2.1 `technical` (59 endpoints, ~9.6k lines)

Dependency picture: the indicators are thin wrappers over **pandas_ta** (`df.ta.<name>(...)`) plus pandas for the
index/column plumbing. OpenBB wrote its own algorithms only for: the six realised-volatility estimators and cones
(`helpers.py`), Clenow, Fibonacci levels, FRAMA, drawdown, returns_stats, Hurst (R/S and DFA), the candlestick
detectors, divergence swing logic, crossover/breakout event logic, the regime classifier, screen/compose, the
correlation endpoints, and relative rotation. ADF/KPSS/ACF/PACF in `stationarity`/`autocorrelation` use statsmodels;
`returns_stats` uses scipy `skew`/`kurtosis`.

#### Indicator list by family (endpoint -> key params and defaults; implementation)

| Family | Endpoint | Defaults (as declared) | Implementation | Stdlib port |
|---|---|---|---|---|
| overlay | `sma` `ema` `hma` `wma` `zlma` | length 50 | pandas_ta | S |
| overlay | `tema` `dema` | length 10 | pandas_ta | S |
| overlay | `kama` | length 10, fast 2, slow 30 | pandas_ta | S |
| overlay | `vwma` | length 10 | pandas_ta | S |
| overlay | `frama` | window 10 (must be even) | **own**: Ehlers FRAMA. N1/N2/N3 = (range of first half / second half / full window) divided by length, D = (ln(N1+N2) - ln N3)/ln 2, alpha = exp(-4.6 (D-1)) clipped to [0.01, 1], recursive average seeded with the first close after warm-up | S |
| overlay | `bbands` | length 20, std 2.0 | pandas_ta | S |
| overlay | `donchian` | (lower/upper lengths) | pandas_ta | S |
| overlay | `kc` (Keltner) | length 20, scalar 2.0 | pandas_ta | S |
| overlay | `ichimoku` | (tenkan/kijun/senkou windows) | pandas_ta | S |
| overlay | `supertrend` | length 7, multiplier 3.0 | pandas_ta | S |
| oscillator | `rsi` `stoch` `cci` `fisher` `cg` `williams_r` `mfi` `trix` `ultimate_oscillator` `awesome_oscillator` | williams_r 14; rsi scalar 100, drift 1 | pandas_ta | S each |
| trend | `macd` (12/26/9) `adx` (14) `di` (14, drift 1) `aroon` (25) `choppiness` (14, atr_length 1) | | pandas_ta | S each |
| volume | `obv` `ad` `adosc` (3/10) `vwap` (anchor `D`/`W`/`ME`, a pandas offset alias) | | pandas_ta | S (VWAP anchors need a calendar-bucket rule: S) |
| volatility | `atr` | length 14, mamode `rma` (Wilder), drift 1 | pandas_ta | S |
| volatility | `realized_volatility` | model `yang_zhang`, window 30, `trading_periods` None -> 252, or 365 with `is_crypto` | **own** (helpers.py) | S |
| volatility | `realized_volatility_compare` | all six estimators side by side | **own** | S |
| volatility | `cones` | windows fixed `[3,10,30,60,90,120,150,180,210,240,300,360]`, lower_q 0.25, upper_q 0.75 | **own**: per window, run the chosen estimator over history, report realized (latest), min, lower quantile, median, upper quantile, max | S |
| structure | `fib` | period 120, or explicit start/end date | **own** | S |
| structure | `pivot_points` | method classic/fibonacci/woodie/camarilla/demark; anchor day/week/month | pandas_ta `pivots` | S |
| structure | `demark` | show_all True, asint True | pandas_ta `td_seq` | S-M (9-13 count with perfection rules) |
| stats | `clenow` | period 90 | **own** (polyfit) | S |
| stats | `drawdown` | | **own** | S |
| stats | `returns_stats` | frequency daily, rf 0, optional rolling window | **own**, scipy skew/kurtosis | S |
| stats | `stationarity` | test adf/kpss/both, regression c/ct/ctt/n | statsmodels `adfuller`, `kpss` | M (see 2.3) |
| stats | `hurst` | method rs/dfa, lags 2..100 | **own** (numpy polyfit) | S |
| stats | `autocorrelation` | max_lag 40, use_returns True | statsmodels acf/pacf | S |
| signal | `crossovers` | fast 20, slow 50, mamode sma/ema/wma/hma/zlma | **own** sign-flip logic on pandas_ta MAs | S |
| signal | `breakouts` | donchian or bollinger, length 20, band_std 2 | **own** on pandas_ta bands | S |
| signal | `divergences` | rsi/macd/stoch/cci, lookback 60, min_swing_distance 5 | **own** | S-M |
| signal | `candlestick_patterns` | doji, hammer, engulfing, marubozu, spinning_top | **own**, pure python | S |
| signal | `oscillator_signals` | rsi/mfi/stoch/williams_r/cci vs bands (rsi 70/30, mfi 80/20, stoch 80/20, %R -20/-80, cci +/-100) | **own** on pandas_ta | S |
| signal | `regime` | ADX 14, CHOP 14, ADX threshold 25, CHOP threshold 61.8 | **own** classifier on pandas_ta ADX and CHOP | S |
| multi | `multi` | run N indicators on one series, merge by date as `"<indicator>.<column>"` | **own**, dispatches to the endpoints above | S |
| multi | `screen` | see note 14 | **own** | M (plumbing) |
| multi | `correlation` | rolling pairwise, pearson/spearman/kendall, window 60 | pandas | S (kendall: S-M) |
| multi | `correlation_matrix` | snapshot at as_of_date, optional trailing window | pandas | S |
| multi | `relative_rotation` | study price/volume/volatility, long 252, short 21, window 21 | **own** | S (PersonalBB has RRG) |
| multi | `indicators` | self-describing catalogue (section 4) | **own** | S |

The charting extension (`obbject_extensions/charting/.../plotly_ta`) additionally plots: moving averages, VWAP, ADX,
Aroon, ATR, Bollinger, Donchian, Keltner, A/D, ADOSC, OBV, CCI, Center of Gravity, Clenow, DeMark, Fisher, MACD, RSI,
Stochastic, Ichimoku, support/resistance lines (`srlines`), Fibonacci, plus a `heikin_ashi` candle option. Hard limit:
at most 4 indicator sub-plots under the price panel.

Alignment of EMA seeding, Wilder smoothing and similar conventions with pandas_ta was not verified (library not in the
tree). A port should pin its conventions with test vectors.

#### Methodology notes from reading the code (useful when porting, and as pitfalls to avoid)
1. **Vol estimators** (`helpers.py`). Parkinson: `(1/(4 ln2)) * ln(H/L)^2`, rolling mean, then `sqrt(trading_periods * mean)`.
   Garman-Klass: `0.5 ln(H/L)^2 - (2 ln2 - 1) ln(C/O)^2`. Rogers-Satchell: `ln(H/O)(ln(H/O) - ln(C/O)) + ln(L/O)(ln(L/O) - ln(C/O))`.
   Yang-Zhang: `k = 0.34/(1.34 + (w+1)/(w-1))`, variance = overnight + k * close + (1-k) * RS, **but each term is
   `sum(x^2)/(w-1)` with no mean subtraction** (the textbook estimator uses sample variance about the mean for the
   overnight and close terms), a small bias for daily data. Hodges-Tompkins: std of log returns times
   `1/(1 - h/n + (h^2-1)/(3 n^2))` where **n is taken from the whole series length** (`log_return.count() - h + 1`), not
   from the rolling window, so the correction is a single constant for the whole output. Annualisation constant: 252 (365
   with the crypto flag), explicit `trading_periods` wins. `std` model uses sample std (ddof 1) of ln(C_t/C_{t-1}).
2. **Cones** use those estimators at 12 fixed horizons and take quantiles of the history of the rolling estimate. Same
   idea PersonalBB's `VCON` presumably does (not verified); the novelty is the choice among six estimators.
3. **Clenow**: OLS of ln(price) on t over the last `period` bars; `r2` = 1 - SSres/SStot; annualised slope =
   `exp(slope)^252 - 1`; the endpoint returns `coefficient` = that annualised slope and `annualized_coefficient` =
   slope x R^2 (the Clenow momentum score). Field names are misleading but the maths is the standard one. The fitted line
   is returned for plotting.
4. **Fibonacci** levels are `[0, 0.235, 0.382, 0.5, 0.618, 0.65, 1]` (note **0.235**, not 0.236, and an extra 0.65),
   measured on closes (not highs/lows) over the last `period` bars or between two given dates, direction set by which
   extreme is later.
5. **Hurst** (`R/S` and `DFA`) runs on the **raw `target` column with no differencing**: with default `target=close` the
   series is an I(1) price level, so R/S returns H near 1 ("trending") almost by construction. The docs expect the caller
   to pass returns; the endpoint does not do it. R/S uses non-overlapping blocks per lag (2..99) with no Anis-Lloyd
   small-sample correction; thresholds: > 0.55 trending, < 0.45 mean-reverting. The R^2 of the log-log fit is reported as
   `confidence`. DFA: integrate the demeaned series, linear detrend per box (box >= 4).
6. **`stationarity`** also acts on the raw target (default `close`). Verdict logic: both tests say stationary ->
   `stationary` (or `trend_stationary` if regression is `ct`/`ctt`); both non-stationary -> `non_stationary`;
   disagreement -> `inconclusive`. ADF p < 0.05 means stationary, KPSS p < 0.05 means non-stationary. KPSS supports only
   `c`/`ct` and falls back to `c`.
7. **`returns_stats`** (simple returns): sharpe = mean(excess)/std(excess, ddof 1) x sqrt(periods); **sortino here uses
   `std(ddof=1)` of only the negative excess returns**, i.e. the deviation about their own mean, not the standard
   target-downside deviation. The quantitative extension's `sortino_ratio` instead uses `sqrt(mean(min(excess,0)^2))`
   (proper lower partial moment). Two definitions inside one distribution. Calmar = annualised compound return /
   |max drawdown|; VaR95 = empirical 5% quantile; CVaR95 = mean of returns <= VaR95; rolling mode emits a row per window
   end (O(n x window)).
8. **`drawdown`**: `cum = p/p0 - 1`, `peak = cummax(cum)`, `dd = (1+cum)/(1+peak) - 1`, plus a counter of observations
   since the last peak (named `_days` but it counts bars).
9. **`divergences`**: take the last `lookback` bars; strict local extrema with half-window = `min_swing_distance` (so a
   swing is only known `distance` bars later: look-ahead is inherent in the confirmation date semantics); pair consecutive
   swing highs (or lows); regular bearish = higher price high with lower oscillator; hidden bearish = lower price high with
   higher oscillator; regular bullish / hidden bullish mirrored on lows; `strength` = mean of the normalised price and
   oscillator displacements, clipped to 0-1. The oscillator is read at the same bar as the price swing. Oscillator choice:
   rsi, cci, stoch %K (k=length, d=3, smooth 3), and for MACD the code takes `.iloc[:, 1]`, the second column of the
   pandas_ta MACD frame (in pandas_ta's usual column order that would be the histogram rather than the MACD line; not
   verified because pandas_ta is not in the tree, but worth a test vector if ported).
10. **Candlestick detectors** (pure python, one or two bars): doji = |body|/range <= 0.1; hammer = lower shadow >= 2x
    body, upper shadow <= body, body midpoint in the top third of the range; marubozu = body/range >= 0.95; spinning
    top = 0.05 <= body/range <= 0.3 with shadows within a factor 2; engulfing = real body fully engulfs the previous real
    body with opposite colour. Each emits a 0-1 heuristic confidence. Only five patterns.
11. **`regime`**: `strong_trend` if ADX > 25 and CHOP < 61.8; else `weak_trend` if ADX > 12.5; else `ranging` if CHOP >
    61.8; else `transition`. Because `weak_trend` is tested before `ranging`, `ranging` is reachable only when ADX <= 12.5.
12. **`breakouts`**: close beyond the *previous* bar's band (no look-ahead); emits direction, band, magnitude and bars
    since the last breakout in either direction.
13. **Relative rotation** (`relative_rotation.py`): RS ratio = 100 x asset/benchmark; RS momentum = `ln(1 + pct_change(252)) -
    ln(1 + pct_change(21))` of that ratio (epsilon 1e-10 inside the log); both are then **z-scored over the whole available
    history** (default `normalize` method `z`; min-max and abs-max also implemented). This is not the JdK
    smoothed-and-centred-on-100 RS-Ratio, and the z-scoring uses future data, so the quadrant at a past date depends on
    later data. Study `volatility` uses rolling std of log returns (window 21, annualised 252) in place of price; it needs
    > 504 rows, price/volume > 252 rows. Tails (weekly, 16 periods) are a charting option.
14. **`screen`** (the most interesting design): each `ScreenCondition` = indicator endpoint name + output column name
    (case-insensitive) + operator + value + `indicator_params`. Operators: `gt gte lt lte eq between crossed_above
    crossed_below made_high made_low`; the event operators take `(threshold, lookback_bars)` and look at the last
    `lookback` values. Input is long-format multi-symbol data with a `symbol` column; each symbol is evaluated
    independently by calling the registered indicator endpoints; conditions combine with `and`/`or`; output rows give the
    matched symbol, as-of date, number of fired conditions and the indicator values captured
    (`"<indicator>.<column>"`). `as_of_date` re-anchors history (point-in-time screening).
15. **`multi`**: runs any list of `{indicator, params}` and merges numeric output columns by date under
    `"<indicator>.<column>"` keys; OHLCV passthrough columns are dropped.

### 2.2 `quantitative` (23 endpoints, ~2.1k lines)

| Group | Endpoints | Algorithm (read) | Heavy deps | Stdlib port |
|---|---|---|---|---|
| metrics | `normality` | scipy `kurtosistest`, `skewtest`, `jarque_bera`, `shapiro`; statsmodels `lilliefors` (the field is named `kolmogorov_smirnov_*` but the call is Lilliefors) | scipy, statsmodels | JB, skew and kurtosis tests: S (closed forms; chi-square with 2 df is `exp(-x/2)`); Shapiro-Wilk: M (Royston coefficients); Lilliefors: M (needs tabulated/approximate p-value) |
| metrics | `capm` | resample to month-start last price, pct_change, merge with **Fama-French US factors** (`get_fama_raw`), OLS of excess return on `mkt_rf`; returns beta, R^2 (systematic risk), 1-R^2 (idiosyncratic); minimum-observation guard | statsmodels, famafrench provider (US only) | S (one-variable OLS); PersonalBB has `BETA`, `FCTR`, `NEFIN` for Brazil |
| metrics | `unitroot_test` | statsmodels `adfuller` (maxlag, regression, autolag AIC default) and `kpss` (nlags auto/legacy); flags whether the KPSS p-value was interpolated (table edge) | statsmodels | M |
| metrics | `summary` | count, mean, std, var, min, p25, p50, p75, max | pandas | S |
| rolling | `skew` `variance` `stdev` `kurtosis` `mean` `quantile` | pandas rolling; kurtosis is excess | pandas | S |
| rolling | `rolling.factors` | refit multi-factor OLS on a trailing window every `step` bars, coefficient and t-stat per factor per date | statsmodels | M (OLS with t-stats: matrix solve) |
| stats | `skew` `variance` `stdev` `kurtosis` `mean` `quantile` | scipy/numpy (std and var ddof 1; kurtosis excess) | scipy | S |
| performance | `sharpe_ratio` | rolling: `(mean(r) - rf_period) / std(r) x sqrt(252)`, `rf_period = (1+rfr)^(1/252) - 1`, **fixed 252 periods irrespective of data frequency** | numpy/pandas | S |
| performance | `sortino_ratio` | rolling: `mean(excess)/sqrt(mean(min(excess,0)^2)) x sqrt(252)`; `adjusted=True` divides by sqrt 2 so it is comparable with Sharpe | numpy/pandas | S |
| performance | `omega_ratio` | **a curve over thresholds**: `bins` annualised thresholds from `threshold_start` to `threshold_end`, each converted to per-period `(1+t)^(1/252)-1`, ratio = sum of gains above / (sum of losses below + 1e-6) | numpy | S |
| factors | `factors` | multi-factor OLS per named period (1 Month, 3 Month, YTD, 1 Year, 3 Year, Max): coefficient, p-value, 95% CI, R^2; optional `risk_free_column` is subtracted from the target and dropped from the regressors | statsmodels | M |
| risk_decomposition | `risk_decomposition` | `Var(y) = sum_i beta_i Cov(f_i, y) + Var(resid)`; share_i = beta_i Cov(f_i, y)/Var(y); factor shares add up to R^2 and the residual share is 1 - R^2; correct with correlated factors | statsmodels | M |
| attribution | `attribution` | additive return attribution `sum y = n alpha + sum_i beta_i sum f_i + sum resid` per period; returns contribution and share of the total (arithmetic returns only; log returns for compounding) | statsmodels | M |

The factor group (`factors`, `risk_decomposition`, `attribution`, `rolling.factors`) is designed to pair with the
`famafrench` provider but takes any factor matrix, so PersonalBB's Brazilian factor sets (NEFIN-USP) would drop in.
Shared plumbing (`_factor_helpers.align_inputs`): inner-join target and factor tables on date, subtract RF, require more
than k+1 observations per period.

### 2.3 `econometrics` (21 endpoints, ~1.6k lines)

| Group | Endpoints | Algorithm | Heavy deps | Stdlib port |
|---|---|---|---|---|
| tools | `correlation_matrix` | pandas `corr` (pearson/spearman/kendall, `min_periods`); long data with several `symbol`s pivots on `close` | pandas | S |
| tools | `summary_statistics` | per column: count, mean, std, min, quartiles, max, skew, excess kurtosis | pandas | S |
| regression | `ols_regression`, `ols_regression_summary` | statsmodels OLS with constant and `cov_type`, coefficient table with SE, t, p, CI; summary adds R^2, adj R^2, F, p(F), AIC, BIC, loglik, df and the text summary | statsmodels | M (matrix inverse, t and F distribution functions; HC and Newey-West sandwiches are S on top) |
| diagnostics | `autocorrelation` | Durbin-Watson on OLS residuals | statsmodels | S |
| diagnostics | `residual_autocorrelation` | Breusch-Godfrey LM and F, `lags` | statsmodels | M |
| diagnostics | `heteroskedasticity` | Breusch-Pagan (optionally robust) and White (LM and F) | statsmodels | M |
| diagnostics | `normality` | Jarque-Bera + skew + kurtosis of the residuals | statsmodels | S |
| diagnostics | `variance_inflation_factor` | VIF per regressor (regress each on the others); docs flag > 5 | statsmodels | M |
| time series | `unit_root` | ADF (maxlag, regression c/ct/ctt/n, autolag) with 1/5/10% critical values | statsmodels | M |
| time series | `kpss` | KPSS (nlags), with a `p_value_interpolated` flag | statsmodels | M |
| time series | `cointegration` | **Engle-Granger two-step on every pair** (`utils.py`): OLS `y = c + gamma x`, residual z, short-run `dy ~ z_{t-1}` for alpha, **ADF on the residuals with `maxlag=1, autolag=None`, reporting the ordinary ADF p-value** | statsmodels | S once ADF exists |
| time series | `cointegration_johansen` | statsmodels `coint_johansen` (det_order, k_ar_diff): per rank eigenvalue, trace and max-eigenvalue statistics with 90/95/99% critical values | statsmodels | L (generalised eigenproblem + critical-value tables) |
| time series | `causality` | Granger via `grangercausalitytests` at one lag: ssr F, ssr chi2, LR and parameter-F tests | statsmodels | M (F and chi-square CDFs) |
| time series | `garch` | `arch.arch_model` with mean model, vol process (GARCH/EGARCH/GJR via `o` and `power`), p/o/q, distribution; returns conditional volatility, params/AIC/BIC in `extra` | arch | L (PersonalBB already has GARCH) |
| panel | `panel_random_effects`, `panel_between`, `panel_pooled`, `panel_fixed` (entity/time effects), `panel_first_difference`, `panel_fmac` (Fama-MacBeth) | linearmodels | linearmodels | pooled/between/first-difference: S-M; fixed effects: M; Fama-MacBeth: S-M; random effects: L |

Methodology caveat: the Engle-Granger p-value is the plain ADF p-value on the regression residuals. The correct null
distribution for a residual-based cointegration test differs (MacKinnon cointegration critical values), so this p-value
over-rejects the no-cointegration null. A stdlib port should use the Engle-Granger/MacKinnon tables instead, an
improvement over ODP and directly relevant to PersonalBB's `PAIR`.

### 2.4 Which algorithms can be replicated with stdlib `math`/`statistics`

- **Trivial (S, loops or closed form):** all moving averages (SMA/EMA/WMA/HMA/DEMA/TEMA/ZLMA/KAMA/VWMA/FRAMA),
  Bollinger, Donchian, Keltner, Supertrend, Ichimoku, RSI, stochastic, CCI, Williams %R, MFI, TRIX, ultimate/awesome
  oscillator, Fisher, CG, MACD, ADX/DI, Aroon, choppiness, ATR, OBV, A/D, ADOSC, anchored VWAP, pivot points, DeMark,
  Fibonacci, the six vol estimators and cones, Clenow (closed-form simple regression), drawdown, rolling
  mean/std/skew/kurtosis/quantile, Sharpe/Sortino/Omega/Calmar/VaR/CVaR, Hurst (R/S and DFA, with closed-form
  least squares), ACF and PACF (Durbin-Levinson), Jarque-Bera, D'Agostino skew and kurtosis tests, Durbin-Watson, all
  signal/event detectors, correlation (Pearson, Spearman; Kendall is O(n^2) but fine), RRG, screen/multi plumbing.
- **Medium (M):** a 10-line dense linear-algebra helper (Gauss-Jordan or Cholesky) unlocks OLS with t-statistics, VIF,
  HC/Newey-West errors, the factor-regression family, rolling OLS, Granger (needs the F-distribution CDF via the
  regularised incomplete beta, about 30 lines with `math.lgamma`), Breusch-Godfrey/Breusch-Pagan/White (chi-square CDF via
  regularised incomplete gamma), ADF with AIC lag selection and MacKinnon p-values (a response-surface coefficient table
  of roughly 100 numbers), KPSS (Bartlett long-run variance + small critical-value table), Shapiro-Wilk, Lilliefors,
  fixed-effects panel, Fama-MacBeth.
- **Large (L):** Johansen (non-symmetric eigenproblem + critical-value tables), random-effects panel, the GARCH family
  (non-linear MLE; PersonalBB already has one), Svensson/Nelson-Siegel curve fits (non-linear least squares; M-L).
- Nothing in these extensions needs numpy-only functionality; the real obstacles are the handful of distribution
  functions and critical-value tables listed above.

## 3. Comparison with PersonalBB (README: 125 functions; BACKLOG)

Legend: **Covered** = a PersonalBB function plainly does this per README/BACKLOG; **Partial** = overlaps but a
documented difference exists; **GAP** = nothing in README/BACKLOG corresponds (so it may still exist undocumented).
Value = H/M/L for a Brazil + global research terminal. Effort = stdlib port S/M/L (scale in section 0). Items marked
"(in progress)" are in the BACKLOG "Fincept round 2" table as not yet done.

### 3.1 CHART studies: OpenBB (59 technical endpoints + charting plugins) vs PersonalBB CHART

Documented in PersonalBB: CHART with "indicators" (README); BACKLOG P0 #3 "price chart with studies" lists
SMA, EMA, Bollinger, RSI, MACD as the gap that was closed; a Fibonacci drawing tool (#16, manual levels per ticker);
comparison modes (VS Base 100, total return), replay, multi-timeframe, a stats box in Track mode. Anything beyond that is
undocumented and therefore listed as a GAP to verify.

| OpenBB indicator | PersonalBB | Value | Effort |
|---|---|---|---|
| sma, ema, bbands, rsi, macd | Covered (CHART) | | |
| fib (auto swing levels) | Partial: Fibonacci drawing tool is manual; no auto levels from a lookback or two dates | M | S |
| atr (Wilder), adx + di, aroon, choppiness | GAP (not documented) | H (ATR/ADX), M (Aroon/CHOP) | S |
| stoch, cci, williams_r, mfi, trix, ultimate_oscillator, awesome_oscillator, fisher, cg | GAP | M (stoch, CCI, W%R, MFI), L (the rest) | S each |
| obv, ad, adosc, vwap (anchored D/W/M) | GAP | H (VWAP/OBV), M (A/D, ADOSC) | S |
| donchian, kc (Keltner), ichimoku, supertrend | GAP | H (Ichimoku, Donchian, Keltner), M (Supertrend) | S |
| wma, hma, zlma, dema, tema, kama, vwma, frama | GAP | M (HMA, KAMA), L (the rest) | S |
| pivot_points (classic, fibonacci, woodie, camarilla, demark) | GAP | M | S |
| demark (TD sequential counts 1-13) | GAP | M (Bloomberg users expect it) | S-M |
| srlines (auto support/resistance) | GAP | M | M |
| clenow (momentum regression line + score) | GAP in CHART; momentum exists as a factor (`FACT`/`BTST` MOM) | M | S |
| heikin_ashi candles | GAP | L | S |
| realized_volatility (6 estimators), cones | Partial: `VCON` (vol cones), `GARCH`, `HIVG` (implied vs realised) exist; estimator choice undocumented | M | S |
| relative_rotation | Covered (`RRG`) | | |
| drawdown | Covered (`DRAW`, `PERF` max DD, `RISK`) | | |

### 3.2 Technical signals, regime, screening

| OpenBB | PersonalBB | Value | Effort |
|---|---|---|---|
| `screen` (indicator predicates over a basket; crossed_above/made_high operators; as-of date) | Partial: `SCREEN` (about 440 companies with formulas such as `roe > 15% and dl_ebit < 2`), `W` custom columns, `GEQS` (TradingView global screener, in progress). No technical-indicator predicates on the B3 universe. | H | M |
| `crossovers`, `breakouts`, `oscillator_signals`, `divergences`, `candlestick_patterns`, `regime` (ADX/CHOP) | GAP as signals. Neighbours: `SALT` (price and news alerts), `ANOM` (abnormal moves), `REGM`/`RMAP` (HMM regimes), `VOLS` (GARCH regime), `RBT` (rule back-test per security) | H (crossovers/breakouts/OB-OS as W columns and SALT rules), M (divergences, patterns) | S-M |
| `multi` (many indicators merged per date) / `indicators` catalogue | Partial: `FLDS` (124 fields catalogue), `HELP`, `APIDOC`; no machine-readable indicator parameter schema | M | S |
| `correlation`, `correlation_matrix` | Covered (`CORR`, `CORM`) | | |

### 3.3 Quantitative and econometric analytics

| OpenBB | PersonalBB | Value | Effort |
|---|---|---|---|
| `returns_stats`, `sharpe_ratio`, `sortino_ratio`, `omega_ratio`, rolling mean/std/skew/kurtosis/quantile | Partial/in progress: `PERF` (TWR, vol, max DD, monthly table); shared `perfstats.py` "QuantStats metric set" is done with wiring in progress, PERF statistics tab (G-sub8, in progress). Omega as a curve and rolling variants not documented. | M | S |
| `summary`, econometrics `summary_statistics` | Partial (`QL` SQL, `NB` notebooks, tables) | L | S |
| `normality` (JB, skewtest, kurtosistest, Shapiro-Wilk, Lilliefors) | GAP (`EVTS` has t/Patell/BMP/sign tests; `HYPO` is a hypothesis tester; no normality battery documented) | M | S (JB, D'Agostino) to M (Shapiro, Lilliefors) |
| `unitroot_test`, `stationarity`, econometrics `unit_root`, `kpss` (ADF + KPSS) | GAP | H (needed to sanity-check `PAIR`, `CALC` spreads, `SERIES` transforms) | M |
| `hurst` (R/S, DFA), `autocorrelation` (ACF/PACF) | GAP | M | S |
| `cointegration` (Engle-Granger) | Covered (`PAIR`: pairs and cointegration). ODP's p-value is the plain ADF one (see 2.3), so PersonalBB can be more correct. | | |
| `cointegration_johansen` | GAP | L | L |
| `causality` (Granger) | GAP | M (macro lead-lag: Focus vs IPCA, DI vs FX, commodities vs BRL) | M |
| `ols_regression(_summary)` + diagnostics (`autocorrelation` DW, `residual_autocorrelation` BG, `heteroskedasticity` BP/White, `normality` JB, `variance_inflation_factor`) | GAP as a general regression workbench over any SERIES/CALC ids. Neighbours: `BETA` (regression beta), `FACT`/`FCTR` (factor regressions), `HYPO`. | H | M |
| `garch` | Covered (`GARCH`, `VOLS`) | | |
| `capm` (US Fama-French) | Covered and better for Brazil (`BETA`, `WACC` CAPM, `NEFIN`, `FCTR`) | | |
| `factors`, `rolling.factors`, `risk_decomposition`, `attribution` (multi-factor OLS by period, with t-stats, variance shares, return attribution) | Partial: `FACT` (MOM/LOWVOL/SMB/MKT/VALUE/EP + LEDGER exposures), `FCTR`, `NEFIN`, `ATTR` (Brinson-Fachler), `EXPO`, `RISK` (risk contributions). Missing: rolling factor betas with t-stats, factor variance-share decomposition (shares sum to R^2) and factor return attribution. | M | M |
| panel regressions (pooled, between, FE, RE, first-difference, Fama-MacBeth) | GAP | L (Fama-MacBeth M for factor research) | S-M / L |
| `relative_rotation`, `correlation_matrix` | Covered | | |

### 3.4 Equity

| OpenBB command | PersonalBB | Value | Effort |
|---|---|---|---|
| `equity.price.historical`, `.quote` | Covered (`HP`, `CHART`, `COT`) | | |
| `equity.price.performance` | Covered (`TRA` returns by period/calendar year, `PERF`) | | |
| `equity.price.nbbo` | GAP; not meaningful for B3 retail data | L | - |
| `equity.search`, `.profile`, `.market_snapshots`, `.screener` | Covered (Ctrl+K search, `DESC`, `W`/`MOST`, `SCREEN`) | | |
| `equity.historical_market_cap` | GAP (COMP shows current market cap) | L | S |
| `equity.fundamental.balance/cash/income` (+ `reported_financials`) | Covered (`FIN`: annual/quarterly, as filed, point in time; `FH`) | | |
| `.income_growth/.balance_growth/.cash_growth` | Partial (growth computable from FIN; `FH` has YoY) | L | S |
| `.ratios`, `.metrics` | Covered (BACKLOG #10 ratios, `COMP`, `DESC`) | | |
| `.dividends`, `.historical_splits`, `.trailing_dividend_yield` | Covered (`DIV`, `DVDCAL`, `TRA` DY 12m; #9 dividend and split history) | | |
| `.historical_eps` | Covered (`ERN` past releases with reaction, `EST`) | | |
| `.filings`, `.transcript`, `.management_discussion_analysis` | Covered (`DOCS`/`CN`, `TRNS`, DOCS viewer with AI summary) | | |
| `.management`, `.management_compensation`, `.employee_count` | GAP (Brazil: the CVM Formulario de Referencia carries officers, remuneration and headcount; PersonalBB already reads the FRE for holders and share counts. My inference, not verified against the repo) | M | M |
| `.revenue_per_segment`, `.revenue_per_geography` | GAP (US: SEC XBRL segment tags; Brazil: only in notes to the statements, not structured) | M (US) / L (BR) | M |
| `.esg_score`, `.search_attributes/.latest_attributes/.historical_attributes` | GAP | L | - |
| `equity.estimates.*` (price_target, consensus, forward_eps/sales/ebitda/pe, historical) | Partial: `EST`, `ERN`, `FH` (FactSet consensus, memory-only), COMP forward multiples; only the user's own FactSet seat | M | - (paid data) |
| `equity.calendar.earnings` | Covered (`ERN`) | | |
| `equity.calendar.dividend` | Covered (`DVDCAL`) | | |
| `equity.calendar.splits` | Partial (splits in `DIV`, no calendar view) | L | S |
| `equity.calendar.ipo` | GAP (`MNA` deal scanner in progress is related; B3 IPO calendar not documented) | M | M |
| `equity.calendar.events` | Covered (`CAL`, `ERN`, `CENB`) | | |
| `equity.compare.peers`, `.groups` | Covered (`COMP`, `SETOR`, `RELS`) | | |
| `equity.compare.company_facts` | Partial (`FIN` from CVM/SEC) | L | - |
| `equity.discovery.gainers/losers/active` | Covered (`MOST`: movers and most traded on liquid B3, FII/ETF, BDR, crypto) | | |
| `.undervalued_large_caps`, `.undervalued_growth`, `.aggressive_small_caps`, `.growth_tech`, `.top_retail` | Partial: expressible as `SCREEN` formulas but there are no canned preset screens | M | S (presets) |
| `.filings`, `.latest_financial_reports` | Covered (`ALRT`, `DOCS`, `ERN`) | | |
| `equity.ownership.major_holders`, `.institutional` | Covered (`HDS`: CVM FRE holders/free float; SEC 13D/13G >= 5%; `FHLD` CVM funds holding a stock) | | |
| `equity.ownership.insider_trading` | Covered (`INS`/`PHDC`, BACKLOG "Ownership - insiders" done) | | |
| `equity.ownership.form_13f` | GAP / contradiction: BACKLOG says "full 13F not free", but ODP's `sec` provider ships a `Form13FHR` fetcher for it (EDGAR is free). Worth re-checking | M-H | M |
| `equity.ownership.government_trades`, `.share_statistics` | GAP (US Congress trades: L for this user; share stats ~ `DESC`) | L | - |
| `equity.shorts.short_interest` | Covered (`SI`: B3 lending, FINRA) | | |
| `equity.shorts.fails_to_deliver`, `.short_volume` | GAP (SEC FTD files are free; short_volume slot-only in ODP) | L | S-M |
| `equity.darkpool.otc` (FINRA ATS/OTC weekly volume) | GAP (US only) | L | S-M |

### 3.5 ETF, index, derivatives

| OpenBB | PersonalBB | Value | Effort |
|---|---|---|---|
| `etf.search/info/historical` | Partial (ETFs appear in `MOST`/search/`CHART`; no dedicated ETF info panel documented) | M | S |
| `etf.holdings`, `.nport_disclosure`, `.sectors`, `.countries`, `.equity_exposure`, `.price_performance` | Partial: for B3 funds there is `FUND`/`FUNDS`/`FIIM`/`FHLD`/`FFLOW` (CVM data) and `MEMB` (index portfolios, which is BOVA11's composition); US ETF holdings and look-through (SEC N-PORT, `nport_disclosure`) are GAP | M (global research) | M (XML parsing) |
| `index.constituents`, `.snapshots`, `.sectors`, `.search/.available`, `index.price.historical` | Covered (`MEMB`, `WEI`, `MMAP`/`SETOR`, search, `CHART`) | | |
| `index.sp500_multiples` (S&P 500 P/E, Shiller PE, dividend yield history; slot-only in ODP) | GAP; Brazil analogue (Ibovespa P/E, E/P vs NTN-B) not documented | M | M (needs a source) |
| `derivatives.options.chains` | Covered (`OPT`/`OMON`: B3 chains, Greeks, IV, multi-leg) | | |
| `derivatives.options.surface` | Covered (`IVS`) | | |
| `derivatives.options.unusual` (slot-only in ODP) | GAP (volume vs open interest anomaly list; B3 version needs chain data PersonalBB already has) | M | S-M |
| `derivatives.futures.curve/historical/instruments/info` | Covered (`FUT`/`CT`: DI1, DOL, WIN...; `CURVE`) | | |
| VIX and volatility indices (cboe provider) | Covered (`HIVG`: Cboe vol indices + B3 ATM-IV snapshots) | | |
| Deribit provider: BTC/ETH options and futures chains, DVOL, funding, expirations (OptionsChains/FuturesCurve backed by deribit) | GAP (crypto derivatives; keyless public API) | M | M |

### 3.6 Economy, fixed income, commodity, FX, crypto, news

| OpenBB | PersonalBB | Value | Effort |
|---|---|---|---|
| `economy.calendar` | Covered (`CAL`: IBGE, Copom, Focus, FRED release dates; ForexFactory/TradingView calendars in progress) | | |
| `economy.cpi`, `.pce`, `.unemployment`, `.gdp.*`, `.composite_leading_indicator`, `.house_price_index`, `.share_price_index`, `.interest_rates`, `.money_measures`, `.indicators`/`.available_indicators`, `.country_profile`, `.total_factor_productivity` | Covered (`MACRO`, `SERIES`, `ECON`, `CYCL`, `LIQ`, `INFL`; IMF/OECD/Eurostat/BIS/WB/DBnomics prefixes) | | |
| `economy.balance_of_payments`, `.direction_of_trade`, `.export_destinations` | Partial (BoP series via SGS/IMF/DBnomics; trade by partner not documented. Brazil needs MDIC Comex Stat, outside ODP) | M | M |
| `economy.fred_search`, `.fred_series`, `.fred_release_table`, `.fred_regional` | Covered (`ECON`/`SERIES` search over FRED); release tables and regional GAP | L | S |
| `economy.survey.*` (UMich, regional Fed manufacturing/services, SLOOS, nonfarm payrolls, inflation expectations, BLS) | Covered via `SERIES`/`BLS:` ids (no dedicated survey panel) | L-M | - |
| `economy.central_bank_holdings`, `primary_dealer_positioning/fails`, `fomc_documents` | Partial (`CENB` has FOMC/Copom documents; Fed balance sheet via FRED ids; dealer positioning GAP) | L | S |
| `economy.risk_premium` (country risk premia, slot-only) | Partial (`WACC` editable ERP/CRP) | L | - |
| `economy.shipping.port_info/port_volume/chokepoint_*` (IMF PortWatch) | Covered (`KRNS` logistics map; PortWatch ports/port calls) | | |
| `fixedincome.government.yield_curve`, `.treasury_rates`, `.tips_yields` | Covered (`CURVE`, `YIELDS`, `WIRP`) | | |
| `fixedincome.government.svensson_yield_curve` (slot-only) | GAP (a smooth fitted DI/Tesouro curve; Nelson-Siegel-Svensson least squares) | M | M-L |
| `fixedincome.government.treasury_auctions`, `.treasury_prices` | Partial (`TD` list/prices, `FISCAL:` FiscalData series); auction results GAP. Tesouro Nacional auction results would be the Brazil analogue (my inference) | M | S-M |
| `fixedincome.rate.*` (SOFR, EFFR, projections, IORB, ESTR, ECB, SONIA, AMERIBOR, discount window, OBFR) | Covered (`WIRP`, `SWAP`, `SERIES`, `CENB`) | | |
| `fixedincome.spreads.tcm`, `.tcm_effr`, `.treasury_effr` | Covered via `CALC` spreads/`YIELDS` (no ready-made spread monitor) | L | S |
| `fixedincome.corporate.hqm/spot_rates/commercial_paper/bond_prices`, `.bond_indices`, `.mortgage_indices` | Partial (`CRED` credit spreads, `DEB` debentures, `BOND` pricing); US HQM/OAS indices via FRED ids | L-M | S |
| `commodity.price.spot` | Covered (`GLCO`, `GMM`) | | |
| `commodity.petroleum_status_report`, `.short_term_energy_outlook` | Covered when keyed (`EIA:` prefix, partly live via DEMO_KEY) | | |
| `commodity.psd_data/psd_report` (USDA supply-demand balances), `.weather_bulletins`, JODI oil/gas provider | GAP; USDA PSD for soy/corn/sugar/coffee/beef is relevant to Brazil | M | M |
| CFTC provider (COT, swaps, FX forwards) | Partial (`CFTC:` series; `report()` ready for a COT screen, not built) | M | S-M |
| `currency.price.historical`, `.reference_rates`, `.search`, `.snapshots` | Covered (`CROSS`/`FXC`, `USD`, ECB/PTAX fixings) | | |
| `crypto.price.historical`, `.search` | Covered (`CRYPTO`, Kraken/Hyperliquid/etc.) | | |
| `news.world`, `.company`, `news.rss*` | Covered (`NEWS`, `NSE`, `CN`, `ALRT`). Idea only: user-extensible feed registry (section 4) | L-M | S |
| Fama-French factor library (famafrench provider: factors, breakpoints, regional/country portfolios) | Partial (`NEFIN` for Brazil only); global FF factors GAP | M | S-M |

## 4. How OpenBB structures the surface (ideas PersonalBB's command line and FLDS could adopt)

Evidence for each point is in the files named.

1. **Predictable three-level names: `asset_class.sub_domain.verb_or_noun`.** `equity.price.historical`,
   `equity.fundamental.ratios`, `equity.ownership.insider_trading`, `equity.estimates.price_target`,
   `equity.calendar.earnings`, `equity.discovery.gainers`, `derivatives.options.chains`, `derivatives.futures.curve`,
   `fixedincome.government.yield_curve`, `fixedincome.rate.sofr`, `economy.survey.university_of_michigan`,
   `index.price.historical`. The same `price.historical` leaf exists under equity, etf, index, crypto, currency, so one
   learned pattern covers every asset class. Each extension is a Router with `include_router` for its sub-routers
   (`equity_router.py`, `economy_router.py`). *PersonalBB use:* PersonalBB has flat mnemonics (`PETR4 FIN`); keep them, but
   publish a canonical dotted alias per function in `APIDOC`/`FLDS`/`HELP`/ASK tool names (e.g. `equity.fundamental.ratios`
   = `FIN` ratios tab) so notebooks (`pbb.py`), Excel (`/api/xl/*`) and ASK share one vocabulary.
2. **Standard model + provider extras.** Every command names a standard model (`model="FinancialRatios"`); the standard
   query params and the standard data fields are fixed in `core/.../standard_models/*.py` (about 180 models), and each
   provider adds its own optional params/fields. The caller picks `provider=`. Where providers disagree the standard
   fields still hold (`symbol`, `date`, `open/high/low/close/volume`, `adj_close`, `vwap`, `prev_close`, `limit`,
   `start_date`, `end_date`, `interval`, `country`, `frequency`, `units`: see `utils/descriptions.py`).
   *PersonalBB use:* the FLDS catalogue already has unit/freq/markets/source/basis per field; adopt snake_case canonical
   field ids matching OpenBB's standard names (`period_ending`, `fiscal_year`, `fiscal_period`, `transaction_date`,
   `acquisition_or_disposition`, ...) so a field means the same across brapi/Tiingo/CVM/SEC/Yahoo fallbacks, and show the
   serving source per row (they already label FIXTURE and source).
3. **Standard parameter vocabulary.** Same names everywhere: `symbol` (comma-separated for multiple), `start_date`/
   `end_date` (YYYY-MM-DD), `interval`, `limit`, `country`/`countries`, `frequency`, `units`, `date` (point-in-time
   snapshot), `provider`. The command line could reuse these as tail tokens and as the ASK tool-argument names.
4. **Compute endpoints are pure functions over a supplied table** (`technical`, `quantitative`, `econometrics`): `data`,
   `index`, `target` plus typed params; any command's `.results` can be piped in. *PersonalBB use:* make every analytic
   (the existing quant functions and the new tests in section 5) accept a `SERIES`/`CALC`/`HP` id as its input, and add a
   "send to" menu on any table or chart (macro series -> ADF, regression, Hurst). `globalseries.py` already is the
   universal id registry; this is the missing consumer side.
5. **A self-describing indicator catalogue** (`technical/multi/catalog.py`, endpoint `indicators`): it walks the registered
   endpoints and emits, per indicator: name, category (`overlay`, `oscillator`, `volatility`, `volume`, `trend`,
   `signal`, `structure`, `stats`, `multi`), description, required OHLCV columns (parsed from the docstring), every
   parameter with type, default, `Literal` choices and `gt/ge/lt/le` constraints, output columns with type, nullability
   and description, plus a minimal example call. The docs (`docs/api-reference.md`) are generated from it
   (`_generate_api_reference.py`). *PersonalBB use:* one registry of studies in the worker (name, params, bounds, output
   columns) that drives, at once, the CHART study picker and its parameter dialog, W custom columns, SCREEN predicates,
   SALT rules, ASK tool schemas and `FLDS`. Today those are separate lists.
6. **Event layers with a uniform schema** (`technical/signals/*`): sparse rows `{date, direction, price, band/magnitude,
   strength/confidence}` rather than raw series, so an event stream can be charted as markers, tabulated, alerted on or
   back-tested through one shape. Kinds: crossovers, breakouts, divergences, candlestick patterns, overbought/oversold
   threshold crossings, regime changes.
7. **Condition DSL for screening**: `(indicator, column, operator, value, params)` with event operators that take a
   lookback, combinable with and/or, evaluated per symbol, point-in-time with `as_of_date`. PersonalBB's `SCREEN` has a
   formula language for fundamentals; extend its field set with indicator fields (`rsi(14)`, `sma(50)`, `close >
   sma(200)`, `crossed_above(sma(20), sma(50), 5)`) so technical and fundamental conditions mix in one expression.
8. **Self-describing results**: `realized_volatility` echoes `model`, `window`, `trading_periods` on every row;
   `stationarity` returns the verdict beside the statistics; `unitroot_test` flags whether a p-value was interpolated;
   GARCH puts parameters/AIC/BIC in `extra`. *PersonalBB use:* matches the SNAP "source/as-of/build" idea; add method and
   parameter echoes to every analytic output.
9. **Discovery pairs**: `search` + `info` + `historical` per asset class; `available_indicators` + `indicators` (IMF/OECD/
   ECB); `fred_search` + `fred_series`; `rss_providers` + `rss_feeds` (two-level outlet -> feed picker); `etf.search` etc.
   PersonalBB already has the macro one (`ECON`/`SERIES` search); copy the shape for equity, index, crypto, currency and
   for news outlets.
10. **Command = compute + a separate chart "view" plugin** (`*_views.py` implementing `<ext>_<path>` methods for
    openbb-charting). The data command never knows about rendering; a view can be absent. Maps to PersonalBB's worker route
    (data) vs TypeScript function (view).
11. **Capability honesty**: ODP 5.0 keeps the router slot (`equity.discovery.losers`, `equity.estimates.forward_eps`,
    `index.sp500_multiples`...) even when no bundled provider implements it. PersonalBB could expose a capability matrix
    (`APIDOC`/`SOURCES`): command x implemented? x source x key needed x free/paid, instead of only hiding functions that
    lack a key.
12. **User-extensible news registry**: outlet -> feed keys in code plus `[news.rss_feeds]` overrides in config; PR Newswire has
    a `br` region and GlobeNewswire industry/subject feeds; article-body extraction has per-site rules and a paywall
    fallback. Candidate small win for `NEWS`: an editable feed list (name, URL, language, tags) with the same two-level
    picker.
13. **Provider-set direction**: v5 reduces the default distribution to official/free sources (SEC, FRED, ECB, IMF, OECD,
    BLS, EIA, Fed, Treasury, FINRA, CFTC, USDA, Cboe, Nasdaq, TMX, Deribit, JODI, Fama-French). It validates PersonalBB's
    "free and official data" stance and shows which official sources have well-defined schemas worth copying
    (`sec` Form 13F/N-PORT/FTD, `finra` short interest/OTC, `government_us` Treasury auctions).

## 5. Ranked gaps (value for a Brazil + global research terminal, then effort)

Ranking weighs: usefulness to the user's stated workflows (Brazil equities/rates/macro, quant research, charting,
alerts), how much of it is plain stdlib, and what ODP actually demonstrates (so the design is already proven).

| # | Gap | Value | Effort | Evidence / note |
|---|---|---|---|---|
| 1 | **Full study library in CHART** (ATR, ADX/DI, Stoch, CCI, W%R, MFI, OBV, A/D, ADOSC, anchored VWAP, Ichimoku, Donchian, Keltner, Supertrend, Aroon, CHOP, HMA/KAMA/WMA/DEMA/TEMA, pivots, TD sequential, auto Fib, Heikin-Ashi) | H | S each (about 2 days total for ~35 studies) | OpenBB: about 38 overlay/oscillator/trend/volume/volatility/structure endpoints + charting. PersonalBB documents only SMA/EMA/BB/RSI/MACD (verify first). |
| 2 | **Technical-condition screen** across the W list / B3 universe (`crossed_above`, `made_high`, `gt/lt/between`, lookback, as-of date), mixed with fundamental formulas | H | M | `multi/screen.py`; PersonalBB `SCREEN` is fundamentals-only. |
| 3 | **Signal/event layer** (MA crossovers, Donchian/Bollinger breakouts, RSI/MFI/Stoch overbought-oversold crossings, divergences, candlestick patterns, ADX/CHOP regime) feeding CHART markers, W columns and `SALT` rules | H | M | `technical/signals/*` (read); schema in section 4 item 6. |
| 4 | **Stationarity and memory tests** (ADF with AIC lag and MacKinnon p, KPSS, Hurst R/S + DFA on returns, ACF/PACF with bands) as one panel on any SERIES/CALC/price id | H | M | `stationarity`, `hurst`, `autocorrelation`, `unitroot_test`. Fix ODP's pitfalls (test returns/differences, not price levels). |
| 5 | **Regression workbench** (`REG`): OLS on any SERIES/CALC ids with robust/HAC errors and the diagnostic set (DW, Breusch-Godfrey, Breusch-Pagan/White, JB, VIF), rolling regression with t-stats | H | M (L with every diagnostic) | econometrics `ols_regression*` + `diagnostics`; `rolling.factors`. |
| 6 | **Correct cointegration and lead-lag** in/near `PAIR`: Engle-Granger with MacKinnon critical values, Granger causality (F test), optionally Johansen | M | M (Johansen L) | `time_series.py`, `utils.py`; ODP's EG uses plain ADF p-values (improvable). |
| 7 | **SEC Form 13F-HR holdings** for global names (HDS currently 13D/13G only) | M-H | M | `sec` provider ships `Form13FHR`; BACKLOG states "full 13F not free": re-check, EDGAR info tables are public. |
| 8 | **Realised-vol estimator choice** (Parkinson, Garman-Klass, Rogers-Satchell, Yang-Zhang, Hodges-Tompkins) in `VCON`/`HIVG`/vol views, plus `realized_volatility_compare` | M | S | `helpers.py` formulas read; use proper sample variance in Yang-Zhang and window-n Hodges-Tompkins. |
| 9 | **Factor risk decomposition and return attribution** with Brazilian factors (variance shares summing to R^2, per-period factor contributions, rolling factor betas with t-stats) | M | M | `risk_decomposition`, `attribution`, `rolling.factors`; pair with `FACT`/`NEFIN`/`FCTR`. |
| 10 | **Normality battery** on returns (JB, D'Agostino skew/kurtosis, Shapiro-Wilk, Lilliefors) in PERF/RISK/HYPO | M | S (JB, D'Agostino), M (SW, Lilliefors) | `quantitative.normality`; fat tails matter for the VaR/ES already shown in `RISK`. |
| 11 | **Government auction results** (US Treasury via FiscalData; Tesouro Nacional auctions as the Brazil analogue) | M | S-M | `fixedincome.government.treasury_auctions` (government_us provider). The Brazil source is my inference. |
| 12 | **Options: unusual-activity list** (volume vs open interest) for B3 chains, and **Deribit** crypto options/futures/DVOL/funding | M | S-M / M | `options.unusual` slot; deribit provider has 25 models. |
| 13 | **ETF reverse look-through and holdings** (US N-PORT holdings, sector/country weights, "which ETFs hold X") | M | M | `etf.holdings/.nport_disclosure/.equity_exposure`; B3 side is covered by `MEMB`/CVM fund tools. |
| 14 | **Management, compensation and headcount** per company (Brazil: CVM FRE) | M | M | `fundamental.management*`, `.employee_count` (slot-only in ODP, so no reference algorithm; data-source inference is mine). |
| 15 | **Machine-readable study/field registry and canonical dotted names** (section 4, items 1, 2, 5) so CHART, W, SCREEN, SALT, ASK and FLDS share one definition | H (enabler for 1-3) | M | `multi/catalog.py`, `standard_models/*`. Best done before items 1-3 so they do not each get a bespoke menu. |

Also-rans (documented in 3.x, lower priority): USDA PSD supply/demand and weather for Brazilian agri; CFTC COT screen
(the `CFTC:` `report()` is already written); global Fama-French factors; canned preset equity screens (undervalued,
small caps, growth); Svensson/Nelson-Siegel curve fit; SEC fails-to-deliver and FINRA OTC volume; fred release tables;
panel regressions; Johansen; user-editable RSS feed registry; Heikin-Ashi; Omega curve and rolling Sharpe/Sortino variants
(partly covered by the in-progress `perfstats`).

### Pitfalls to avoid when porting (all found in the code read above)
- Run Hurst and stationarity tests on returns or differences, not price levels (ODP's defaults test `close`).
- Use one Sortino definition (lower partial moment); ODP has two inconsistent ones.
- Use sample variance about the mean in Yang-Zhang; apply Hodges-Tompkins with the window's n.
- Use MacKinnon cointegration critical values for Engle-Granger, not ADF's.
- Do not z-score RRG over the full history if the quadrant at past dates must be reproducible; keep PersonalBB's RRG
  smoothing if it follows JdK.
- Fibonacci standard level is 0.236 (ODP has 0.235); `regime` leaves `ranging` reachable only when ADX <= half threshold.
- Annualise with the data frequency (ODP's `sharpe_ratio` always uses 252).
- Swing/divergence detectors using a centred window confirm `distance` bars late; show the confirmation lag.
