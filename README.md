<div align="center">

# 📟 PersonalBB Terminal

**A keyboard-driven research terminal for Brazilian and global markets, inspired by Bloomberg.**<br>
Quotes, fundamentals, rates, macro, quant tools and an AI analyst, all in one desktop app on free and official data.

![Windows](https://img.shields.io/badge/Windows-desktop%20app-0078D6?logo=windows&logoColor=white)
![macOS](https://img.shields.io/badge/macOS-browser%20mode-555555?logo=apple&logoColor=white)
![Tauri](https://img.shields.io/badge/Tauri-2-24C8DB?logo=tauri&logoColor=white)
![TypeScript](https://img.shields.io/badge/TypeScript-UI-3178C6?logo=typescript&logoColor=white)
![Python](https://img.shields.io/badge/Python-3.11%2B%20·%20stdlib%20core%20%2B%20optional%20packs-3776AB?logo=python&logoColor=white)
![Functions](https://img.shields.io/badge/functions-506-ff9800)
![Tests](https://img.shields.io/badge/tests-3500%2B-2ea44f)
![Supabase](https://img.shields.io/badge/accounts-Supabase-3ECF8E?logo=supabase&logoColor=white)

<br>

<img src="docs/screenshots/theme-classic.png" alt="PersonalBB in the Classic theme" width="100%">

[Highlights](#-highlights) ·
[Themes](#-themes) ·
[Functions](#-functions) ·
[Shortcuts](#%EF%B8%8F-keyboard) ·
[Getting started](#-getting-started) ·
[Architecture](#%EF%B8%8F-architecture) ·
[Accounts & security](#-accounts--security) ·
[Development](#-development)

</div>

---

## ✨ Highlights

- ⌨️ **Command-line first.** Type `PETR4 FIN`, `WIRP`, `AAPL US CHART 5MIN` and the function opens. Ctrl+K opens a search for securities, functions and commands, with an *Ask ASK* tab.
- 🪟 **A desktop of panels.** Free windows you drag, resize and overlap, with optional Windows-style snapping. Panels in colour-linked groups (A–F) follow the same ticker. You can save workspaces and pop a panel out into its own window.
- 🚀 **Launchpad outside the terminal.** `LP` opens the Launcher, a small window of its own. Every component you add is another loose window on any screen, and they stay open when the terminal closes. Save views, switch pages, tile, undo. `BLP` opens the function on screen this way, `LP PETR4 GP` any command.
- 🇧🇷 **Brazil in depth.** CVM filings and statements, B3 quotes, DI1 curve, Copom path implied by the curve, Focus, Tesouro, debentures, FIIs, options, short interest, CVM fund holdings and flows.
- 🌎 **US, global and crypto too.** SEC EDGAR, Tiingo (including IEX intraday), FRED, world indices, commodities, FX and crypto exchanges, with the same functions on every market. Stocks on other exchanges open by their Yahoo symbol, no extra word needed: `SAP.DE CHART`, `7203.T DESC`, `HSBA.L`, `EURUSD=X` (indices: `^N225 YF`; `PETR4.SA` opens the native B3 ticker).
- 🗺️ **Global macro catalogue.** World Bank, DBnomics (≈90 providers: IMF, OECD, Eurostat, ECB, BIS, ILO…), Eurostat, OECD, BIS, BLS, BEA, EIA, US Treasury FiscalData and CFTC positioning, all searchable in `ECON` and usable in `SERIES`/`CALC` (connectors ported from FinceptTerminal; see `docs/fincept-review.md`).
- 📐 **Quant toolkit:**
  - GARCH volatility and *Vol State* regimes, HMM market regimes
  - factor research, portfolio optimiser and back-testers
  - pairs and cointegration, vol targeting, scenarios, VaR/ES and Brinson attribution
- 🤖 **ASK, an AI analyst** on your own Anthropic key. It answers from the terminal's own data with source chips, can open panels for you, and summarises filings and news. A daily spending cap applies.
- 🔐 **Accounts and an encrypted key vault.** Sign in once per computer. Your API keys and workspaces sync between computers, encrypted on your computer before they are stored (what that does and does not protect: `docs/vault-crypto-review.md`).
- 🎨 **Classic by default**, with an amber command line, grey bars and square controls.

## 🎨 Themes

PersonalBB opens in Classic. Use **Options** to change the appearance. `FONTS` sets a font per kind of text using an installed font or a font file you have rights to.

<details>
<summary><b>📸 More screenshots</b></summary>
<br>

**Vol State** (`PETR4 VOLS`): the GARCH state shown big, the phase space, the transition matrix and a 10-year regime timeline with replay.

<img src="docs/screenshots/vol-state.jpg" alt="Vol State panel" width="80%">

</details>

## 🧭 Functions

506 functions, each opened by a mnemonic. Every one has `HELP <FN>`. Click a group to expand it.

<details open>
<summary><b>📈 Markets and monitors</b></summary>

| Function | What it does |
|---|---|
| `NRGP` · `CRKS` · `CARC` | Physical energy prices (EIA spot), refining cracks, hub spreads, coal and gas benchmarks, Brazilian pump prices |
| `ELXN` · `SPRK` · `UOUT` · `LCOE` · `ISO` | Brazilian PLD and system, spark spreads, US power hubs, outages, generation cost |
| `AGRI` · `CCAL` · `BARG` · `CRVP` | Agriculture fundamentals (WASDE with revisions, USDA PSD, CONAB, IBGE), crop calendar, US grain barge rates and Brazil freight, commodity relative value |
| `FXFIX` · `BDXY` · `XNDF` | Central-bank fixings side by side, a computed dollar index, traded NDF and cross-currency basis |
| `BFIX` · `FIXI` · `EFP` · `FXFA` · `XCCY` | Intraday fixings computed at the benchmark windows, every fixing of a pair on a date, CME FX futures and EFP, covered-interest parity by tenor, cross-currency basis |
| `OTC` · `XECR` · `XDF` · `XODF` | Emerging currencies by country, bank forecasts for EM currencies, your FX pricing and derivative defaults |
| `EMKT` (`EMG`) · `EMEQ` · `MRV` · `WEIF` | Emerging and developed markets monitor, the largest EM listed companies, cross-country relative value, world index futures |
| `W` | Watchlists in the terminal's worksheet: 2-day and 60-day graphs, filled %1D, in-cell bars, relative-volume bars, d/xd flags, custom columns (right-click a header to remove, insert, sort or move), undo/redo, grouping by Top/Bottom, **sector** or your own groups |
| `CHART` · `GPC` · `GPO` · `HS` · `GPTR` | Candles/line/OHLC/high-low/range distribution, intraday (1–90 min), comparisons (`VS CDI`, Base 100, total return), ratio/formula panes (`EXPR:`), indicators, drawings, replay, multi-timeframe, paper trading, `.pptx`/PDF slide export |
| `HSN` · `HSP` · `SGP` · `MAE` · `LTEC` | Chart patterns found automatically on one security or across an index (head and shoulders, double/triple tops, triangles, wedges, flags, cup and handle) with target, invalidation and in-sample hit rate; normalised (base 100) and percentage spreads of two securities; statistical spread with OLS/TLS hedge ratio, z-score bands, half-life and ADF; moving-average envelope |
| `IGOC` · `IGPF` · `IPTS` · `ITAS` · `PTPS` · `WLPR` · `KAOS` | Intraday Ichimoku, Fibonacci, parabolic SAR and stochastics; daily SAR and Williams %R; Hurst exponent |
| `GIP` · `GIPS` · `GIPW` | Intraday charts with configurable interval, compact view and sliding window. Use Edit → Chart Functions Settings to change defaults. |
| `HSE` · `SGIP` · `ISGP` · `VAT` · `VBAR` · `GEDU` · `TDEF` | Intraday spreads (price, statistical, 30 days); volume at time and volume bars; study explanations, definitions and your default parameters |
| `GFLD` · `MGR` · `GR` · `GRET` | Fields over time with ±1/2σ bands and percentile (`PETR4 GE`), several fields with bands, two fields or securities with ratio and spread, compared changes |
| `IRR` · `SKEW` · `VCMP` · `MCCL` | Return rankings by sector, option skew term structure and smiles, implied vs realised volatility, McClellan oscillator |
| `MAPS` | Global perspectives map: pipelines, maritime trade flows, chokepoints, industrial facilities, climate risk zones, geopolitics, spatial zone impact analysis, Table/Chart/News views and presentation export |
| `GD` · `TEAR` | Graphic dashboard and one-page tear sheet |
| `COT` · `HP` · `MOST` · `MMAP` | Quote table, historical prices, movers, intraday market map (sunburst by sector or region) |
| `WEI` · `GMM` · `GLCO` · `CROSS` · `CRYPTO` · `USD` | World indices, global macro movers, commodities, cross rates and fixings, crypto, dollar monitor |
| `CGRID` · `SEAS` · `TRA` · `CLOCK` | Chart grid, seasonality, total return, world clock with weather |
| `BRDTH` | B3 market breadth: A/D line, McClellan, % above 20/50/200-day averages, new highs/lows, TRIN, Zweig thrust — IBOV/IBrA/SMLL, a sector or a W list |
| `PRED` | Prediction markets (Kalshi, Polymarket; read-only): categories, search, probability chart, order book, rules; FOMC / Copom / CPI odds |
| `WSL` · `WLIB` | Sample worksheets (real tickers and index members, live tiles) and the worksheet library: numbering, versions, trash, templates, import and share as files |
| `COMM` · `CT` · `CCRV` · `CFVL` | Commodity product catalogue, listed contracts, futures curves and fair values (ICE public pages, Yahoo futures) |
| `LINE` · `DSET` | Commodity flows (ENTSOG gas, EIA, Comex Stat, UN Comtrade, energy-charts) and a dataset library with pivots (JODI, USDA PSD, Pink Sheet, IMF WEO, Eurostat, EEX, GSCPI) |
| `FXFC` · `FXFM` · `FXIP` · `FRD` · `ALLQ` · `OVML` | FX forecasts (official surveys, forwards, models, measured accuracy), implied/realised vol and distributions, forwards, all quotes by feed, option pricer |
| `CRPR` · `FXCA` · `WCR` · `DMMV` · `SDRV` | Sovereign ratings, currency calculator, world currency rates, money-market moves, DTCC swap-repository volumes |
| `BRMFX` | brapi macro, FX and crypto catalogues and LEDGER valuation |
| `DEFI` | DeFi monitor (DefiLlama): TVL by chain and protocol, stablecoins (BRL-pegged flagged), DEX volume, fees, yield pools; crypto Fear & Greed |

</details>

<details>
<summary><b>🏢 Companies and equity research</b></summary>

| Function | What it does |
|---|---|
| `AGEX` | Which B3 companies depend on which commodity, and how (producer, processor, consumer, volume) |
| `PGEO` · `TECH` · `STDY` | Revenue by region, product and segment; technical indicator dashboard; chart studies and models |
| `DESC` · `FIN` · `FLDS` | Company card; statements (annual/quarterly, as filed, point in time); field catalogue |
| `TKRS` · `BFLD` | brapi v2 tickers: old codes resolved to current ones, renames, data coverage (also for the portfolio); brapi's field dictionary |
| `KPI` · `GUID` · `COV` · `LITI` · `IFS` | Operating KPIs, guidance, covenants and contingencies the AI reads in each company's releases (every item quoted from the document), and the same KPIs across industry peers |
| `DDM` · `PEBD` · `MRGC` · `PFP` | Dividend discount model, valuation bands, merger accretion/dilution, point and figure chart |
| `RVC` · `RVH` · `MGF` | Relative value against peers (scatter with fit, residual and z-score; histogram with percentile); fundamentals over time beside peers (margins, growth, ROE/ROIC, leverage, TTM) |
| `RV` | Relative valuation, editable peer groups and historical premiums |
| `COMP` · `DCF` · `WACC` · `EST` · `ERN` | Peers, valuation (FCFF or residual income for banks), cost of capital, estimates and surprises, earnings calendar |
| `DIV` · `DVDCAL` · `HDS` · `INS` · `MEMB` · `RELS` | Dividends, dividend calendar, shareholders, insider trades, index members, share classes / ADRs / BDRs / debt |
| `SCREEN` · `SETOR` | Screen ~440 companies with formulas (`roe > 15% and dl_ebit < 2`); sector panel |
| `GEQS` | Global equity screener on TradingView's scanner (~40 markets, presets, editable criteria; rows open SAP.DE / 7203.T / AAPL.US) — unofficial, personal use |
| `MNA` | M&A deal scanner: SEC deal filings (S-4, merger proxies, tender offers, 13E-3, 425, 8-K, activist 13D) and CVM material facts (incorporação, fusão, OPA…), grouped into deals; keyword-based |
| `MGMT` · `CACS` | Officers, board, committees and pay (CVM FRE; Yahoo / SEC Form 4 elsewhere); corporate-action calendar (earnings, dividends, events) |
| `SEGM` · `OWNN` · `FDMT` | brapi v2: revenue by segment and activity (per company, compare an activity, the portfolio's economic exposure); ownership network graph and the portfolio's control summary; fundamentals table of tickers or the portfolio |
| `IDS` · `CNPJ` · `GOVC` · `CO2` | Identifier map (ticker ↔ ISIN ↔ FIGI ↔ LEI ↔ CNPJ ↔ CIK, source and confidence per link) and GLEIF LEI tree; Receita Federal CNPJ registry, partners and legal-entity group (monthly load, `bigdata` pack); government contracts and payments (PNCP, Portal da Transparência); Climate TRACE emitting assets |
| `SPLC` | Supply chain map: customers, suppliers, partners, competitors, investors and investees with the disclosed value of each link (SEC XBRL customer concentration of the company and of the filers naming it, 13F / 13D-G, CVM FRE, TradingView peers, AI reading of the filings with quotes checked word for word) as Sankey, table, 3D network, chord, tree, world map and sectors |
| `ALTD` | Alternative data per company: a KPI nowcast from spending panels (estimate vs. consensus and reported, with the panel's past error), quarter to date, KPI correlation, trend and inflections of app ratings and ranks, web rank, store counts (All the Places), search interest and Wikipedia views; reported KPIs read from 8-K press releases, consensus captured point in time. Model estimates, never company data |
| `DS` · `DOCV` | Document search (EDGAR full text, CVM, local corpus) with trends, topics and excerpts; document viewer with bookmarks and annotations |
| `DOCS` · `CN` · `ALRT` · `RATG` · `TRNS` | CVM filings with an as-filed viewer, company news, material-fact alerts, credit ratings, earnings-call transcripts |
| `DDIS` · `TBLX` | PDF pack: debt maturity schedule from statement notes, tables of any filing PDF (CSV) |

</details>

<details>
<summary><b>🏦 Macro, rates and fixed income</b></summary>

| Function | What it does |
|---|---|
| `CBRT` · `ECB` · `BOJ` · `BOE` · `BOC` · `RBA` · `PBOC` · `SNB` · `CBR` · `RBI` | Central banks: rate, CPI, target, real rate, balance sheet, reserves, meetings, releases |
| `FOMS` (`FOMV`) | FOMC/Copom statement diff, votes and dissents, Fed projections and dot plot |
| `FCI` · `CLI` (`LEAD`) · `IFMO` | Financial conditions, OECD leading indicators, activity surveys |
| `COUN` · `EMRV` (`MRV`, `EMKT`, `EMG`) | Country panel and EM/DM comparison |
| `EIU` | Country report: forecasts side by side, medium-term outlook, sovereign, currency, banking, political and structural risk |
| `WFII` · `EQRP` | US portfolio flows by country (TIC); equity risk premiums (Damodaran) |
| `SURV` · `CPFC` | Rate/inflation/GDP forecasts side by side; commodity price forecasts |
| `RFR` · `BTMM` · `FWCM` · `GC3D` · `ICVS` · `ILBE` | Overnight RFRs and money markets, forward matrix, curve surface and comparisons, breakevens (US/BR) |
| `COC` · `HZ1` · `ASW` · `PDH1` · `YLDH` | Bond carry and roll-down, duration/convexity, horizon scenarios, I/Z/asset-swap spreads, DI1 hedge, yield history |
| `SOVM` · `WIR` · `DLIB` | Sovereign panel (yields, spreads, ratings, debt/GDP), Treasury and Eurex bond futures, swap and futures conventions library |
| `WS` (`SW`, `IRSB`) · `OIS` · `NSV` · `VCUB` · `BBAM` · `BBTI` · `EMMR` · `SWIL` · `ILBI` | Swap and OIS curves by currency (DTCC), swaption vols and a vol cube, term rates, T-bills, EM policy rates against swaps, inflation swaps, IMA indices |
| `IRDD` · `WBF` · `HG` (`FIHG`) | Swap pricer from typed terms, rate futures (CME, ICE, OSE), DV01 hedge with futures and swaps |
| `OAS1` · `FIBC` · `PXAM` · `BLRV` · `MOSB` · `MSM` · `SS` · `TED` | Option-adjusted spreads and call analysis, composite bond fair value, credit relative value, most active bonds, spread monitor, swap and funding spreads |
| `NIM` · `SND` · `STGO` · `CDRA` · `SPLY` · `MNPL` · `SMUN` · `PICK` | New issues, structured-note pricing, US state ratings, muni rating actions, muni supply, new-issue calendar (CA, NY, Midwest, Philadelphia), muni bond search, one dealer's current muni offerings |
| `WB` · `WBIX` · `WCDM` · `SRSK` · `RATC` · `RATT` | World bond yields and indices, sovereign CDS, sovereign risk, rating changes and transitions |
| `PMI` · `OECD` · `BYFC` · `ISLM` · `BBT` · `DDISH` · `SDIR` | Global PMIs, OECD indicators, yield forecasts and term premium, Islamic finance, T-bills panel, debt distribution history, statistics directory |
| `DOE` · `REFO` · `NRGZ` · `ECO10` | EIA weekly petroleum and gas storage against the 5-year range, rigs, refining, refinery incidents by unit, release calendar |
| `CARX` · `EMIS` · `CDM` | EU carbon auction price, CO2 by country and sector, CDM projects |
| `OPEC` · `BIOM` · `STORM` · `GCAS` · `UNTC` | OPEC production and required levels, biofuels, storms near energy assets, unit converter |
| `OIL` · `NRG` · `NRGF` · `NRGS` · `SWPP` · `CLOP` · `CMBQ` | Oil and energy menus, energy futures by contract month, strip and swap-strip calculators, crude swaps and physical, composite quotes across exchanges |
| `CRUD` · `NATG` · `EGAS` · `COAL` · `BTU` · `RVP` | Crude spot grades, US/UK/European/Asian gas, coal benchmarks, every fuel per MMBtu, commodity relative value |
| `APIS` · `RIG` · `LNG` · `BURN` · `FDM` · `ENST` | API bulletin with consensus, rig counts, US LNG cargoes, gas burn, world oil and gas balances (EIA, JODI) |
| `ICE` · `VOLT` · `FLSW` · `PVMO` · `NEFW` | ICE futures, energy volatility, power flows (ONS, EIA-930, ENTSO-E), solar spot and module prices, energy-transition research and scorecard |
| `EMIT` · `EMNA` · `ESG` | Emissions by company (EPA GHGRP) and in North America; ESG scores (WBA, ISS), climate targets (SBTi) and what a company reports |
| `NRGB` | Energy prices by contributor (EIA, NYMEX, ICE, National Gas, B3, CCEE, ANP) and public OTC energy swap trades (DTCC) |
| `CPF` · `CPLY` · `CRR` · `FMV` · `BBAR` · `IHC` | Commodity price consensus, one-commodity playbook, ranked returns, BCOM movers, analysis library, company and commodity exposure |
| `ETOP` · `CTOP` · `ENRG` | Top energy and commodity news, energy news by subject |
| `MACRO` · `SERIES` · `ECON` · `CALC` · `VINT` | Indicator tiles; any SGS / FRED / Ipeadata / IMF / ECB series, plus World Bank `WB:`, DBnomics `DBN:`, Eurostat `ESTAT:`, OECD `OECD:`, BIS `BIS:`, BLS `BLS:`, BEA `BEA:`, EIA `EIA:`, US Treasury `FISCAL:`, CFTC COT `CFTC:` and Yahoo `YF:`; country statistics; a formula workbench over series; vintages and revisions |
| `CAL` (`ECO`, `WECO`) · `FOCUS` · `NOWC` · `CENB` | Economic calendars: agenda and weekly views of ~49 countries (official BR/US + TradingView, FXStreet, ForexFactory), regions and groups (`CAL G7`, `CAL EA`, `CAL US FR DE JP`), saved calendars, release alerts, CSV/TSV/.ics export, release-history drawer (survey, actual, prior, revised, surprise, z); Focus expectations, IBC-Br nowcast, Copom/FOMC documents |
| `BECO` · `FEDS` | Economics hub (numbered function tiles with live mini figures, PersonalBB indicators, upcoming high-relevance releases, recent surprises) and Fed Sentiment Tracker (a transparent PersonalBB dictionary model, not an official measure, scoring FOMC statements, minutes, speeches and testimony; index with rolling mean and FOMC markers, per-document reader with hawkish/dovish cues, speakers, method page) |
| `ECFC` (`ECOF`) | Economic forecasts by country, region or world: actuals and a median composite of free official and survey projections (IMF WEO, OECD EO, EC AMECO, ECB staff, Fed SEP, Philadelphia Fed SPF and Livingston, ECB SPF, BCB Focus / Top 5), estimates marked, per-contributor popups, recession probability, forecast evolution chart and headlines (`ECFC JPN`, `ECFC USA Q`) |
| `WMA` (`ECAN`) | World Macroeconomic Analyzer: contributions of each component to CPI / HICP / IPCA, GDP, payrolls and US consumer spend, with the published headline line, drill-down tree, heat map, weights and transforms (MoM, YoY, QoQ, SAAR, 3M/3M, T3M) |
| `ECTR` (`TRADE`, `WTRD`) | Trade flows: latest monthly goods trade with KPIs and top partners (OECD IMTS, US Census), bilateral history and partner rankings (IMF IMTS), concentration (HHI, top-N shares by partner or HS2, OECD BIMTS) and value added embedded in imports (OECD TiVA Sankey of value-added origin, exporter, exporting industry and importer; labelled MODEL) |
| `ECST` (`WES`) | World Economic Statistics: per-country concept tree, tables by source (University of Michigan Surveys of Consumers, FRED, BCB SGS, Ipeadata, OECD, IMF, World Bank) with breakdown tabs (age, region, income, gender, education), transformations, frequency and range, docked chart of the selected rows, saved views |
| `SMF` | PersonalBB Second Measure: consumer spending panels by category and region (US Census, Chicago Fed CARTS, Visa Spending Momentum; BR Stone, IBGE PMC, Pix by sector), spending by income band (NY Fed), and licensed transaction-panel files you import: observed sales by brand, product mix (e.g. sign-ups by plan) and custom cohorts |
| `FCST` | Forecast any series or security: ETS / Holt-Winters, auto-ARIMA, Theta, ensemble, 80/95 % bands, rolling-origin back-test (`FCST SGS:433 12`, `FCST PETR4 20`) |
| `CURVE` · `YIELDS` · `WIRP` · `SWAP` · `TERMP` | Yield curves (DI1, Tesouro, UST, ECB…), sovereign yields, implied Copom/FOMC path, swaps, term premium and Taylor rule |
| `CYCL` · `INFL` · `LIQ` · `FLOW` · `CRED` | Business-cycle quadrant by country, inflation breakdown and breakevens, liquidity, investor and FX flow, credit spreads |
| `BANKS` / `FEDM` / `TRACE` | BCB bank peers and credit, New York Fed markets, FINRA bond volumes and breadth |
| `BOND` · `TD` · `DEB` · `FUT` | DU/252 bond pricing, Tesouro Direto, debentures and CRI/CRA, B3 futures (DI1, DOL, WIN…) |
| `SRCH` · `COMB` | Fixed-income search with autocomplete (indexer, years to maturity, 12.431, ANBIMA rate, CVM sector, issuer, ISIN, Tesouro) and a bond's comparables (same issuer, same indexer and similar duration) with the range, mean, std and z of the rate differential over the local ANBIMA history; both results drag onto a PBQuant notebook |
| `FUTOPT` | B3 futures options chain, Greeks, implied volatility and open interest (DI1, DOL, IND) |
| `YASQ` · `CDSW` · `SWPM` · `OVMX` | QuantLib pack: bond theoretical value off DI1/UST (debentures DI+/%CDI/IPCA+, Z-spread, callable OAS), ISDA CDS, DI × pré / SOFR swaps, barrier/digital/Asian/American options |

</details>

<details>
<summary><b>📐 Quant, volatility and derivatives</b></summary>

| Function | What it does |
|---|---|
| `GARCH` · `VOLS` · `VCON` · `HIVG` · `IVS` | GARCH volatility, Vol State regimes, volatility cones, implied vs realised vol, implied-vol surface |
| `REGM` · `RMAP` · `RRG` · `CORR` · `CORM` · `BETA` | HMM regimes, multi-asset regime map, relative rotation graph, correlation (pair and clustered matrix), beta |
| `FACT` · `FCTR` · `NEFIN` · `EVTS` · `HYPO` | Factor research, Brazil factor exposures, NEFIN-USP factors, event studies, a hypothesis tester you can write in plain language |
| `BT` · `BTST` · `RBT` · `PAIR` · `PORTOPT` | Strategy backtesting & optimization (`BT`: multi-factor rule builder, 1,000+ Monte Carlo scenarios, Pareto scatter, trade table and tear sheet), portfolio back-test, rule back-test per security, pairs and cointegration (Engle–Granger; Johansen, Granger and MacKinnon with the `analysis` pack), optimiser (also HRP, Black–Litterman with views, min semivariance, CVaR/CDaR, lot allocation) |
| `ALGO` · `LEAN` | Run QuantConnect LEAN Python algorithms (126 from the Fincept catalogue + your own in STATE/algos) on PersonalBB daily data: symbol substitution, fills, fees, QuantStats-style results |
| `OPT` · `OBT` · `SI` | B3 options chains and Greeks, option-strategy back-test, short interest and securities lending |
| `ANOM` · `DRAW` | Abnormal moves; a drawdown (stress) signal with its history |
| `LAB` | Research lab, 28 local studies kept as versions (input, result and code hash): point-in-time universes and audited observations for PQL, experiments with a reserved sample, blind case studies, forecast calibration, expectation and credit models, physical-flow and document evidence, book and cost models, portfolio and risk decompositions, and a tested panel builder |
| `REG` · `SDIAG` | Regression workbench on any securities, SERIES ids or CALC expressions (OLS/GLSAR, robust and HAC errors, DW/BG/BP/White/JB/VIF, rolling betas; needs the `analysis` pack); series diagnostics: distribution, normality, tails, memory (+ Shapiro–Wilk, Lilliefors, Anderson–Darling and distribution fits with the pack) |

</details>

<details>
<summary><b>💼 Portfolio, risk and journal</b></summary>

| Function | What it does |
|---|---|
| `HOME` | Start-of-day screen, the first workspace when the app opens (Settings → Workspace: open on the last one instead): portfolio P&L from the ledger, alerts fired since the app was last open, today's calendar and the week's earnings for your lists and holdings, the top-ranked news; an AI summary button, off until pressed, goes through ASK and its portfolio opt-in |
| `LEDGER` · `PORT` · `PERF` | Append-only ledger, positions with average cost and realised P&L, TWR/MWR against benchmarks; `PERF STATS` QuantStats-style tear sheet |
| `PLAN` · `CIX` | Goals and retirement Monte Carlo (fan, success, safe withdrawal, required contribution); custom basket indices (10 weighting methods, saved, usable as `NAME.CIX`) |
| `RISK` · `ATTR` · `EXPO` · `SCEN` · `VTGT` | VaR/ES and stress, Brinson attribution, exposure by sector/currency/factor, scenario shocks, vol targeting and position sizing |
| `ALOC` | Model portfolios with a target allocation: free-form sleeves with an optional asset class, target %, drift bands in p.p., equal / custom / MINVAR / RP / MAXSHARPE weights inside a sleeve, drift of the LEDGER against the target, and a read-only rebalance (new money or a full rebalance, in lots, with sells flagged for IR; CSV) |
| `TEV` · `POPT` · `ATTD` | Tracking error on the PBB-BR1 factor model (CTEV by factor, class and security; risk change), task-based portfolio optimisation (goals, universes, constraints, frontier, back-test, trades), attribution dashboard; `SCEN GRID`: historical and factor-shock grid, Port / Bmrk / Diff by class |
| `TESE` · `DECI` | Investment theses (target and invalidation become alerts) and a decision journal with reviews and hit-rate stats |
| `RMS` · `NOTE` · `UDF` · `RMSI` · `RMST` | Research management: notebook with boolean search over your notes and imported Office/email/PDF files (synonyms, filters, trends, alerts), research notes with versions, comments and the fields published with them, custom `UD_*` fields with history, the idea-stage pipeline (days and price change in stage, rec, target, expected return) and the buyside tearsheet (thesis, quant/ESG/valuation, idea lifecycle chart); ASK reviews a thesis against consensus, earnings and news |
| `SALT` | Price and news alerts |

</details>

<details>
<summary><b>🧾 Funds, news, AI, data and tools</b></summary>

| Function | What it does |
|---|---|
| `REITP` · `REITBR` (`FIIREIT`) · `REITUS` | FIIs as listed real estate (Bloomberg's REIT convention): class, P/NAV, P/FFO, cap rate, vacancy, class percentiles; the sector by class, NTN-B spread, Brazil vs US REITs |
| `PDF` | Personal defaults in one place (language, time zone, sources) |
| `FII` · `FIIS` · `FIIM` · `FUND` · `FUNDS` · `FHLD` · `FFLOW` | Real-estate and listed funds, CVM monthly reports, funds holding a stock, fund net flows |
| `LOOK` · `FCOMP` · `CROWD` · `ICOMP` · `FSCR` | Portfolio look-through (funds and ETFs opened to the final assets, overlap, concentration), fund/ETF holdings with drill-down, fund money by company, index composition from the tracking ETF, fund screener (brapi v2) |
| `REGS` | Regulatory intelligence: rules, proposals, consultations, guidance and enforcement from regulators, central banks, legislatures and standard setters (Brazil, Americas, EU, UK, APAC, global), top regulation news, policy spotlight, comment-deadline calendar, jurisdiction × policy-area tracker, searchable archive with facets, subscriptions, reader with ✦ AI briefing from the official text ([docs/regs.md](docs/regs.md)) |
| `TOP` · `FIRS` · `SEAR` | Top stories ranked by coverage across 29 international feeds and the Brazil feed, First Word desks (wires, SEC 8-K, per-symbol headlines), unified search |
| `BRIEF` (DAYB, MORN) | Morning brief: a daily edition in sections (Need to Know … Nice to Know) built without AI from the news stores, today's calendar, KRNS signals and quotes; hero, dual-axis charts, listen with the system voice, archive, optional AI rewrite |
| `NTRD` (NT) | News Trends: tickers ranked by news reader activity, news sentiment, social sentiment (StockTwits), news volume, social volume and social velocity (ApeWisdom) over 1H–1W, with Δ Price, Δ AVAT, the most relevant headline and a 7-day chart; `@W` / tickers restrict it to a list |
| `AIOD` | Automated security summary of a B3 or US stock: template text of the session against its peer group and the index, pre-market inside its window, related headlines, market insights (52-week/5/30-day moves, forward P/E, dividend yield, short interest or B3 lending) with linked functions; Save as Note / Send / Translate; optional AI paragraph |
| `BI` · `BNEF` | Research by industry on public sources (158 feeds, key data, companies, events, podcasts; `BI <industry> VIEW`: an on-click AI analyst view whose every item cites the public inputs); energy transition data and tools (OWID, Ember, ONS, CCEE, EIA outlooks) |
| `NEWS` · `NSE` · `ALT` | Market news (official + press, topic filter, ✦ AI brief), full-text search of the local corpus, alternative data |
| `NI` · `MCN` | Thematic news channels (36 channels answering Bloomberg's NI and N codes: energy, credit, private markets, ESG, transport…) classified by dictionary and, on a click, by AI over headlines and leads; your own channels |
| `TNI` · `STNI` · `MNI` · `READ` · `NRR` | Ranked top stories and advanced search, stock top news, most-covered stories, companies and topics by press coverage, local reading history |
| `NSEH` · `NZPD` · `TTS` · `GPMR` | Search history and operators, news preferences, narration with local voices, chart of the most-covered security |
| `ASK` | AI research assistant (Claude): answers from the terminal's data with source chips, charts/tables in the answer, follow-up chips, awareness of the open panels, reusable workflows; opens functions for you |
| `QL` · `NB` · `SNAP` · `XL` · `APIDOC` | Read-only SQL (✦ ask in plain language), notebooks, reproducible snapshots, Excel formulas, local API reference |
| `BQNT` · `BQAP` | PBQuant Desktop: JupyterLab research environment in its own window, with the `pql` data library, an examples catalogue, projects with snapshots and notebooks published as apps; `BQAP` lists the apps and pins them to the Launchpad (optional `pbquant` pack, [docs/pbquant.md](docs/pbquant.md)) |
| `RTN` | Command routines: scripts of terminal commands and exports with variables, B3-calendar dates and foreach over W lists, with run history |
| `AIR` · `SHIP` | Aircraft (adsb.lol) and vessels at Brazilian ports (AISStream) |
| `LP` · `BLP` | Launcher: opens functions as loose windows outside the terminal; saved views and pages |
| `SOURCES` · `IMPORT` · `STATUS` · `PTIM` · `USERS` · `FONTS` · `HELP` · `LAST` | Data connectors and key vault, manual B3 COTAHIST import, worker status, panel timing (render time and long tasks per function, local), account admin, fonts and theme, help, history |
| `TSDB` | Local time-series store: what the collector keeps of the securities you follow (1-minute bars, closing quotes, roll-ups), space against the budget, retention, recorded gaps |

</details>

Securities use Bloomberg-style ids:
- `PETR4` for B3;
- `AAPL US` / `AAPL.US` for the US;
- `BTC CRYPTO` for crypto;
- `CDI`, `IBOV`, `BRENT`, `DOLAR` for indices, commodities and FX.

`DEMO3` is a fictional company for offline testing and is always labelled FIXTURE.

## ⌨️ Keyboard

| Keys | Action |
|---|---|
| <kbd>Ctrl</kbd>+<kbd>K</kbd> · <kbd>F2</kbd> · <kbd>/</kbd> · any letter | Search and command line |
| <kbd>Ctrl</kbd>+<kbd>T</kbd> · <kbd>Ctrl</kbd>+<kbd>Shift</kbd>+<kbd>T</kbd> | New panel · new panel in its own window |
| <kbd>Ctrl</kbd>+<kbd>1</kbd>…<kbd>9</kbd> | Focus panel 1–9 |
| <kbd>Alt</kbd>+<kbd>←</kbd> | Back (panel history) |
| <kbd>F1</kbd> | Help for the active function |
| <kbd>Ctrl</kbd>+<kbd>Shift</kbd>+<kbd>E</kbd> · <kbd>Ctrl</kbd>+<kbd>C</kbd> | Export the panel as CSV · copy a table as TSV |
| <kbd>Del</kbd> | Remove the selected row from a W list |
| number + <kbd>Enter</kbd> | Pick a numbered row or menu item |

Shell commands:
- `LAYOUT 2x2|1+2|3x1|AUTO|CASCADE|1`
- `:snap on|off`
- `:theme …`
- `:lang pt|en`
- `:tz <IANA>`
- `:alias on` (muscle-memory aliases such as `DES`, `GP`, `FA`)

## 🚀 Getting started

### Windows: installed app
Build the per-user installer (no admin rights needed):

```powershell
powershell -File scripts\package.ps1
```

It downloads the official Python 3.13 embeddable package once, checks its SHA-256, builds the hash-locked wheelhouse of the optional packs (`scripts\build-wheelhouse.ps1`, ≈ 215 MB; `-NoPacks` leaves it out) and runs `tauri build`. The installer is ≈ 233 MB. Run the setup it produces; its window offers to install PBQuant Desktop too (the `analysis` and `pbquant` packs, from the bundled wheels). On first launch the app asks you to sign in or create an account (see [Accounts & security](#-accounts--security)).

### Windows: from source
Needs Python 3.11+ and Node (pnpm or npm). Rust is only needed for the native window and for the optional Rust kernels (`scripts\build-native.ps1`; faster GARCH/HMM fits, same results; Python 3.12+).

```powershell
powershell -File scripts\dev.ps1 worker    # terminal A: Python worker (stdlib core, nothing to install; optional packs: dev.ps1 packs status)
powershell -File scripts\dev.ps1 web       # terminal B: UI with hot reload at http://127.0.0.1:1431 (worker 18111; -Slot 2: 1432 / 18112)
powershell -File scripts\dev.ps1 desktop   # or: the native window
powershell -File scripts\dev.ps1 test      # Python tests + TypeScript check
powershell -File scripts\dev.ps1 env       # print the slot's ports and folders (starts nothing)
```

### macOS (browser mode)
```bash
brew install python@3.12 node@22
cd PersonalBB/apps/desktop && npm install && cd ../..
PYTHONPATH=sidecar/src python3.12 -m personalbb_worker                 # terminal A
node apps/desktop/node_modules/vite/bin/vite.js apps/desktop           # terminal B
```

Then open <http://127.0.0.1:1431> (Windows, `dev.ps1` slot 1) or <http://127.0.0.1:1420> (the macOS commands above) and sign in under `SOURCES` to load your keys from the account vault. On Windows, a source checkout keeps its own state and download cache under `%LOCALAPPDATA%\PersonalBB-Dev` and never uses the installed app's folder or ports 1420 / 18100. On macOS, keys can also live in the Keychain or in environment variables.

### API keys
Every key is optional; each one unlocks more data. Save them in `SOURCES`, which stores them in your account vault when signed in, otherwise in the OS credential store. Environment variables also work; see `.env.example`.

| Key | Unlocks |
|---|---|
| `BRAPI_TOKEN` | B3 quotes, history, dividends; Pro: fundamentals, futures, options, intraday |
| `TIINGO_API_KEY` | US daily prices and dividends, IEX intraday |
| `FINNHUB_API_KEY` | Live US quote, profile, consensus, company news |
| `FRED_API_KEY` | US macro, ALFRED vintages |
| `SEC_USER_AGENT` | SEC EDGAR (your name + e-mail, required by the SEC) |
| `ANTHROPIC_API_KEY` | ASK and the ✦ AI features |
| `COINGECKO_API_KEY` · `AISSTREAM_API_KEY` · `OPENSKY_*` | Crypto profiles · vessels · aircraft |
| `BLS_API_KEY` (optional) · `BEA_API_KEY` · `EIA_API_KEY` | US labour/prices (more quota and series names) · US national accounts · US energy |
| `POLYGON_API_KEY` | US daily prices when Tiingo is missing or fails (else Yahoo) |

Keyless and always on: World Bank, DBnomics, Eurostat, OECD, BIS, US Treasury FiscalData, CFTC, Kraken, Kalshi, Polymarket, DefiLlama, alternative.me, and Yahoo Finance, TradingView and ForexFactory (unofficial, personal use).

## 🏗️ Architecture

```mermaid
flowchart LR
  subgraph Desktop["Tauri shell (Rust)"]
    UI["Web UI<br/>TypeScript · Vite<br/>panels, search, themes"]
    SUP["Worker supervisor<br/>health · respawn · sign-in"]
  end
  W["Python worker<br/>127.0.0.1:18100<br/>stdlib core · optional packs · SQLite cache"]
  SRC[("Data sources<br/>CVM · B3 · BCB · brapi · SEC<br/>Tiingo · FRED · ECB · IMF …")]
  AI[("Anthropic API<br/>ASK")]
  SB[("Supabase<br/>accounts · encrypted vault<br/>settings sync")]
  UI -- "HTTP /api" --> W
  SUP -. "starts and watches" .-> W
  W --> SRC
  W --> AI
  W --> SB
```

- **UI** (`apps/desktop/src`): one module per function, lazy-loaded. The panel manager handles windows, snapping, workspaces and link groups. The shell provides the top bar, search, function gallery and themes.
- **Optional packs** (`packs.py`, [docs/packs.md](docs/packs.md)): numpy/pandas/scipy/statsmodels (`analysis`), matplotlib (`plots`), pydantic (`schema`) and JupyterLab/ipywidgets/plotly/Voilà (`pbquant`, PBQuant Desktop) ship as hash-locked wheels in the installer and are installed per user only after a confirmation; a function that needs one shows an install card, and everything else runs without them.
- **Worker** (`sidecar/src/personalbb_worker`): routes registered per module. It has a bounded HTTP pool, single-flight fetches with retries, per-source circuit breakers, a raw cache with a size limit, daily SQLite backups and a cross-site request guard.
- **Shell** (`apps/desktop/src-tauri`): starts and supervises the worker, replaces stale or dev workers, and requires sign-in in installed builds.

<details>
<summary><b>📁 Repository layout</b></summary>

```text
apps/desktop/        Tauri app: src/ (UI), src-tauri/ (Rust shell), tests/
sidecar/             Python worker (src/personalbb_worker) and its test suite
supabase/            Accounts schema: migrations, rollbacks, SQL tests
scripts/             dev.ps1, package.ps1, recover-key.py, storage and theme tools
notebooks/           Research notebooks and the pbb.py Python client
excel/               Excel formula add-in
docs/                Design notes, plans, research, screenshots
```
</details>

## 🔐 Accounts & security

- **Accounts v2** (`docs/auth-v2.md`):
  - **Sign-in:** username + password, checked against the Supabase project `personalbb` (private `pbb` schema).
  - **Protection:** bcrypt cost 12, per-computer sessions in the OS credential store, 8-failure lockout, 60-day idle sessions.
  - **Activation keys:** creating an account needs a key (`PBB-XXXXX-…`) that the administrator generates in `USERS`. The key starts an N-day licence, and renewal adds days.
- **End-to-end encrypted key vault:**
  - **Encryption:** API keys are encrypted on your computer before they leave, with a key derived from your credentials. The server stores only ciphertext.
  - **Sync:** workspaces, W lists and preferences sync the same way.
  - **Password change:** re-encrypts the vault.
- **Recovery:** `scripts/recover-key.py` uses a single-use, expiring code. Only its SHA-256 reaches the operator.
- **Privacy:** ASK keeps your portfolio and account data out unless you allow it. Keys are never shown back in the UI or written to the repository. A source checkout never asks for sign-in.

## 🧪 Development

- **Tests:**
  - 1700+ Python tests: `python -m unittest discover -s sidecar/tests -t sidecar/tests`, with `PYTHONPATH=sidecar/src`
  - UI tests: `npm test` in `apps/desktop`
  - type check: `tsc --noEmit -p apps/desktop`
- **CI** (`.github/workflows/ci.yml`): Python suite, accounts SQL on Postgres 16, UI typecheck/tests/build/boot-JS budget and a Windows build. A nightly canary calls the live sources and opens an issue when one breaks.
- **Rust kernels** (`sidecar/native`, PyO3): optional Rust twins of the GARCH likelihood and the HMM fit, bit-identical to the Python code that stays as fallback. Build with `scripts\build-native.ps1`; `PERSONALBB_NATIVE=0` turns them off; DIAG shows whether they loaded. Details in `sidecar/native/README.md`.
- **Tools:** `pnpm run budget` checks the boot-JS budget; `pnpm run smoke` opens every function in fixtures mode. `PERSONALBB_MODE=fixtures` runs fully offline.
- **Disk-friendly:** no per-edit builds, shared pnpm/Cargo/Vite stores outside the repo; the worker core is stdlib-only and optional, hash-locked packs are installed only after the user confirms (docs/packs.md). `scripts\dev-storage.ps1 status` reports usage.

## 🗺️ Roadmap

- [ ] Code-signed installer (the script is ready; it needs a certificate)
- [ ] Data refresh while the app is closed (scheduled task)
- [ ] B3 order execution (researched in `docs/pesquisa-execucao-ordens/`)
- [ ] Brazil tax helpers (IRPF/DARF), manual credit ratings, M&A tags
- [ ] Paid-only data (consensus, evaluated pricing): see `docs/paid-data-sources.md`

---

<div align="center">
<sub>
Personal project, not affiliated with Bloomberg L.P. or NoFiting; the names are used only to describe the look.
Data belongs to its providers and is used under their terms, mostly for personal use.
Proprietary terminal typefaces are not shipped.
</sub>
</div>
