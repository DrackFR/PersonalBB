# FinceptTerminal review (v4.5.1, 2026-11-09)

What PersonalBB took, and can still take, from [FinceptTerminal](https://github.com/Fincept-Corporation/FinceptTerminal)
(source checked out at `Desktop\TerminalSources\FinceptTerminal-4.5.1`). Fincept is a C++/Qt app that shells out to
~1,150 Python scripts built on pandas, requests, yfinance, ccxt, akshare and similar packages. PersonalBB's worker is
**stdlib only**, so nothing is copied verbatim: each connector is rewritten against the provider's public REST API with
`net.py`, and analytics are re-implemented from the formulas.

Paths: **F** = `fincept-qt` in the Fincept checkout, **P** = this repo.

## 1. Connectors ported (round 1)

All are SERIES/ECON/CALC prefixes through `globalseries.py` unless noted, and appear in `SOURCES` with a live test.
Checked live on 2026-11-09 through an isolated worker: all 45 keyless example ids, ECON search, CALC across prefixes,
`.YF` securities in CHART, Kraken as crypto venue. BEA is unit-tested only (no key); EIA was partly checked with EIA's
public DEMO_KEY. `/api/series-catalogue` lists every prefix with worked examples.

Id notes: the worker upper-cases ids, so each module restores case itself. CALC accepts only `[A-Z0-9_.]` after the
colon: Yahoo ids use `IDX_` for `^` and `_` for `=` (`YF:IDX_N225`, `YF:EURUSD_X`); DBnomics/Eurostat ids with a `-`
work in SERIES but not in CALC (`dbnomics.calc_id()` gives a CALC-safe form for DBN).

| Prefix / place | Provider | Key | Fincept reference |
|---|---|---|---|
| `WB:` | World Bank WDI | — | `scripts/worldbank_data.py` |
| `DBN:` | DBnomics (≈90 providers: IMF, OECD, Eurostat, ECB, BIS, ILO, AMECO…) | — | `src/services/dbnomics/` |
| `ESTAT:` | Eurostat | — | `scripts/eurostat_data.py` |
| `OECD:` | OECD SDMX | — | `scripts/oecd_data.py` |
| `BIS:` | BIS (policy rates, property prices, credit gap, EERs) | — | `scripts/bis_data.py` |
| `BLS:` | US Bureau of Labor Statistics | optional | `scripts/bls_data.py` |
| `BEA:` | US Bureau of Economic Analysis | required | `scripts/bea_data.py` |
| `EIA:` | US Energy Information Administration | required | `scripts/eia_data.py` |
| `FISCAL:` | US Treasury FiscalData | — | `scripts/fiscal_data.py` |
| `CFTC:` | CFTC Commitments of Traders | — | `scripts/cftc_data.py` |
| `YF:` and `<symbol>.YF` ids | Yahoo Finance chart API (unofficial, personal use) | — | `scripts/yfinance_data.py` |
| crypto venue | Kraken public OHLC | — | `scripts/exchange/*` (ccxt) |
| US prices fallback | Polygon.io / Massive | required | `scripts/polygon_io_data.py` |

**Not ported, by design:** AkShare and Baostock (China A-shares, need the akshare/baostock packages and scrape
Chinese sites), broker and exchange trading (ccxt order placement), LLM agent frameworks, QuantLib/qlib/vectorbt
wrappers.

## 2. Enhancements to existing PersonalBB functions (ranked)

Sizes: S ≈ a day, M = a few days, L = a week or more. Every gap was checked by grepping P before listing.

| # | Fincept feature | PersonalBB target and gap | Feasibility | Size |
|---|---|---|---|---|
| 1 | Open-interest analytics: totals, put/call ratio by OI and volume, max pain, GEX per strike (`F/scripts/Analytics/options/oi_tracker.py`, `gex_calculator.py`, `src/screens/fno/`) | `OPT`: shows OI but no max pain, GEX, PCR or OI build-up; `brapi_options.py` already stores OI and OI change | pure math; data in brapi Pro | S |
| 2 | Strategy templates (18) and probability of profit, target-date curve, net greeks (`src/services/options/StrategyTemplates.cpp`, `StrategyAnalytics.cpp`) | `OPT` payoff has no templates, PoP or net greeks | pure math | S |
| 3 | US option chains from Cboe delayed quotes (`scripts/cboe_data.py`, `cdn.cboe.com/api/global/delayed_quotes/options/<SYM>.json`) | `OPT`, `IVS`, `HIVG` are B3-only | keyless, 15-min delay; personal-use terms | M |
| 4 | VIX futures term structure (`cboe_data.get_futures_curve`) | `HIVG`: no VX curve / contango view | keyless JSON | S |
| 5 | Extended performance stats: Sortino, Calmar, Omega, tail ratio, Ulcer, IR/TE, capture ratios, rolling Sharpe/vol/DD (`Analytics/backtesting/base/advanced_metrics.py`, `QuantStatsView.cpp`) | `PERF`, `TRA`, `BTST` | numpy-only formulas | S |
| 6 | Quality/distress scores: Altman Z, Piotroski F, Beneish M, Graham number (`src/services/equity/EquityValuationModels.cpp`) | `FIN`, `DESC`, `SCREEN`, `COMP` (none present); also as SCREEN fields | inputs exist (CVM, SEC, pitshares) | S–M |
| 7 | ~25 more technical studies: Keltner, Donchian, PSAR, CCI, Williams %R, MFI, CMF, Aroon, Vortex, TRIX, KST, StochRSI, ROC, KAMA, PPO… (`scripts/technicals/*`) | `CHART` studies (`indicators.ts`, `studies.ts`) | port formulas to TS | M |
| 8 | Technical rating gauge voting RSI/MACD/SMA/CCI/MFI/Stoch/W%R/ROC (`EquityResearchService.cpp:943`) | `CHART` / `DESC` / `TEAR` side box | needs #7 | S |
| 9 | More optimisers: HRP, Black–Litterman, min semivariance, CVaR/CDaR, discrete allocation (`pyportfolioopt_wrapper/core.py`) | `PORTOPT` (min-var, max-Sharpe, RP, EW only) | rewrite; HRP reuses CORM clustering | M |
| 10 | Prediction-market odds (Kalshi, Polymarket Gamma) (`src/services/prediction/`) | `WIRP` US (FOMC odds), `CAL` (CPI/payroll ranges), `CENB` | keyless reads | M |
| 11 | More sovereign yields: BoC Valet, RBA, SNB, Riksbank SWEA, Norges Bank (`boc_data.py`, `rba_data.py`, …) | `YIELDS`/`CURVE` (US, EU, JP, UK, BR today) → CA, AU, CH, SE, NO | keyless | M |
| 12 | S&P 500 valuation history: CAPE, P/E, earnings and dividend yield since 1871 (`scripts/multpl_data.py`) | `WACC` ERP is a 5% placeholder; `TERMP`; a `MULTPL:` prefix | HTML scrape, fragile | S |
| 13 | Football-field valuation chart (`corporateFinance/valuation/football_field.py`) | `DCF`: DCF bear/base/bull + COMP ranges + 52w + EST targets in one chart | pure | S |
| 14 | Options-implied earnings move (`src/screens/fno/MultiStraddleChart`) | `ERN`: ATM straddle / spot vs past reactions | B3 chain (US via #3) | S |
| 15 | Push notifications: Telegram, ntfy, Discord, Slack, webhook, e-mail (`src/services/notifications/providers/`) | `SALT`, `ALRT`, `TESE` are in-app only | urllib/smtplib; tokens in the vault | S |
| 16 | US screening from SEC XBRL frames (one tag for every filer per call) (`scripts/sec_xbrl_data.py`) | `SCREEN` is CVM-only | keyless (SEC user agent) | M |
| 17 | Crypto Fear & Greed (alternative.me) and DeFiLlama stablecoins/TVL | `CRYPTO`, `GMM` | keyless | S |
| 18 | GLEIF LEI parents/children, OpenFIGI ticker↔ISIN↔FIGI (`lei_data.py`, `openfigi_data.py`) | `RELS`, `HDS` | keyless (OpenFIGI rate-limited) | S |
| 19 | News velocity/keyword/multi-source spike signals (`src/services/news/NewsSignalDetector.cpp`) | `NEWS` clusters but has no spike flags | pure | S |

## 3. New functions worth adding

**Status 2026-11-09:** all six built (`PRED`, `DEFI`, `BRDTH`, `PLAN`, `MNA`, `CIX` — `INDX` is a B3 index ticker), plus `GEQS` (TradingView scanner), `CAL GLOBAL` (TradingView + ForexFactory), `ALGO` (LEAN engine, 126 runnable algorithms), `FCST`, PORTOPT HRP/BL/CVaR and `PERF STATS` from the skip list's library wrappers (ported to stdlib).

| # | Proposal | Fincept source | Size |
|---|---|---|---|
| 20 | `PRED`: read-only prediction-markets monitor (Kalshi, Polymarket): economics/Fed/Brazil categories, probability history, order book; feeds #10 | `src/screens/polymarket/`, `src/services/prediction/` | M |
| 21 | `DEFI`: chain/protocol TVL, stablecoin supply by peg (incl. BRL stablecoins), fees, bridges | `scripts/defillama_data.py` | S–M |
| 22 | `BRDTH`: real B3 breadth from our own data — A/D, % above 50/200d, new highs/lows, McClellan (Fincept's is a 50-stock proxy; idea only) | `src/screens/dashboard/MarketPulsePanel.cpp` | M |
| 23 | `PLAN`: goal/retirement Monte Carlo on the LEDGER with IPCA/Focus inflation, contributions and withdrawals | `src/screens/portfolio/views/PlanningView.cpp` | S–M |
| 24 | `MA`: M&A deal scanner (EDGAR full-text: S-4, DEFM14A, SC TO, 13E-3, 8-K 1.01/2.01) + CVM IPE keywords (incorporação, OPA) — the README roadmap's "M&A tags" | `corporateFinance/deal_database/deal_scanner.py` (already urllib) | M |
| 25 | `INDX`: user-built basket indices (cap, equal, capped, factor, risk-parity weights) vs IBOV on the BTST engine | `src/screens/portfolio/views/CustomIndexView.cpp` | M |

## 4. Remaining Fincept connectors, ranked for this terminal

| Connector | Keyless | Use |
|---|---|---|
| Cboe delayed quotes (index snapshots, option chains, VX curve) | yes | #3, #4 |
| Kalshi market data / Polymarket Gamma | yes (reads) | #10, #20 |
| SEC XBRL frames | yes (user agent) | #16 |
| DeFiLlama, alternative.me | yes | #17, #21 |
| multpl | yes (scrape) | #12 |
| BoC, RBA, SNB, Riksbank, Norges Bank; BoE IADB (SONIA, full curves) | yes | #11 |
| GLEIF, OpenFIGI | yes | #18 |
| UN Comtrade (preview keyless, 500 rows) | partly | BR trade partners next to Comex Stat |
| StatCan, UK ONS, ILOSTAT (ILO also via `DBN:`), OWID, EconDB | yes | ECON breadth |
| TCMB, BNM, CNB, NBP, MNB, HNB, BNR, BoI | yes | EM FX/rates peers |
| FMP, Twelve Data, Alpha Vantage, EODHD | key | international fundamentals/prices (EODHD is already the paid pick in `docs/paid-data-sources.md`) |
| Frankfurter, open.er-api | yes | skip: duplicate ECB/PTAX |

## 5. Skip list

- AkShare, Baostock, `asia_markets`: package dependencies and Chinese scraping.
- Trading screens (equity/crypto/algo trading, wallets, Kalshi/Polymarket order placement); B3 execution is a separate open decision.
- LLM agent frameworks (`agent_*`, `alpha_arena`, `ai_quant_lab`/qlib, `vision_quant`, MCP servers): `ASK` covers this.
- Library wrappers (QuantLib screen, statsmodels, functime, gluonts, gs_quant, skfolio, vectorbt/zipline/backtesting.py, quantstats/ffn): port formulas instead (#5, #9).
- `scripts/strategies/*`: QuantConnect LEAN algorithms.
- Typed-input textbook calculators (`Analytics/economics/*`, `alternateInvestment/*`).
- ForexFactory calendar (Selenium), TradingView scanner/calendar (unofficial, terms risk), Fincept's own account API.
- Already in PersonalBB: node/report/code editors, notes, Excel, bond analytics, maritime/geopolitics (SHIP/KRNS).

## Licence note

Fincept is AGPL-3.0. Re-implementing public endpoints and formulas (which the stdlib rule forces anyway) copies no
AGPL code. Copying Fincept files verbatim would bring AGPL obligations if PersonalBB is ever distributed or offered
over a network to others; for a private, single-user copy there is no obligation.
