# Data sources (inventory)

Generated from `sidecar/src/personalbb_worker/sources_inventory.py` (task C09, checked 2026-11-10); do not edit by hand:
`python sidecar/src/personalbb_worker/sources_inventory.py --markdown > docs/sources.md`. `test_sources_inventory*.py` fails when a connector
has no entry, when an entry contradicts a constant in the code, when a route's ASK class differs from the entry,
when the FactSet display-only rule is broken in any channel, or when this file is out of date.

Fields marked *unverified* were written from provider documentation or memory, not from the code or a live call.
`basis` of a delay: code = stated in the module, docs = provider documentation not re-checked, unverified = not known.

## Common behaviour (net.py)

- Retry: HTTP 429/502/503/504 are retried twice with doubled backoff; a Retry-After above 10 s is not waited for.
- Breaker: 5 consecutive unhealthy answers open a per-source breaker for 60 s (answers 'fonte temporariamente indisponível').
- Stats: net.STATS keeps last_ok / last_error_at per source name; the SOURCES panel state and the canary read it.

## Summary

| id | source | auth | export | ASK | storage | fixtures | canary |
|---|---|---|---|---|---|---|---|
| `cvm` | CVM Dados Abertos | none | allowed | public | sqlite_and_raw_cache | cvm | cvm_cad |
| `cbfeeds` | Feeds de imprensa dos bancos centrais *(no panel row)* | none | allowed | public | sqlite_cache | tests: test_cbank_panels.py | gap |
| `fedsep` | Federal Reserve (projeções SEP) *(no panel row)* | none | allowed | public | sqlite_cache | tests: test_cbank_panels.py | gap |
| `ifo` | ifo Institute (clima de negócios) *(no panel row)* | none | allowed | public | sqlite_cache | tests: test_country_panels.py | gap |
| `damodaran_erp` | Damodaran Online (prêmio de risco) *(no panel row)* | none | personal_use | public | sqlite_and_raw_cache | tests: test_country_panels.py | gap |
| `tic` | Tesouro dos EUA (TIC) *(no panel row)* | none | allowed | public | sqlite_cache | tests: test_flows_forecasts.py | gap |
| `wbcmo` | Banco Mundial (Commodity Markets Outlook) *(no panel row)* | none | allowed | public | sqlite_and_raw_cache | tests: test_flows_forecasts.py | gap |
| `rfr_feeds` | Overnight RFR administrators (NY Fed, ECB, BoE, BoJ, SNB, BoC) *(no panel row)* | none | allowed | public | sqlite_cache | tests: test_rfr.py | gap |
| `energyfeeds` | Energia (EIA, ONS, ANP, NRC, NOAA, NASA, UNFCCC) *(no panel row)* | none | allowed | public | sqlite_and_raw_cache | tests: test_energyfeeds.py | gap |
| `energymkts` | Energia física (EIA diário, National Gas, Alberta, B3 CBIO, ICE, DOE GNL, Dallas Fed, BCE SPF) *(no panel row)* | none | personal_use | public | sqlite_and_raw_cache | tests: test_energymkts.py | gap |
| `isoprices` | Preços horários por operador (CAISO, MISO, ISO-NE, NYISO, PJM, energy-charts) *(no panel row)* | key_optional | allowed | public | sqlite_cache | tests: test_isoprices.py | gap |
| `gridfeeds` | ONS disponibilidade e intercâmbio; EIA-930 *(no panel row)* | none | allowed | public | sqlite_and_raw_cache | tests: test_gridfeeds.py | gap |
| `carbonfeeds` | Carbono: ICAP, Berkeley VROD, tokens BCT/NCT *(no panel row)* | none | personal_use | public | sqlite_and_raw_cache | tests: test_carbonfeeds.py | gap |
| `ghgrp` | EPA GHGRP (emissões por instalação) *(no panel row)* | none | allowed | public | sqlite_cache | tests: test_emissions.py | gap |
| `geoassets` | NHC previsão (ArcGIS) e WRI Global Power Plant Database *(no panel row)* | none | allowed | public | sqlite_and_raw_cache | tests: test_stormwatch.py | gap |
| `anbima_tpf` | ANBIMA títulos públicos (mercado secundário) *(no panel row)* | none | personal_use | public | raw_file_cache | tests: test_pxam.py | gap |
| `snd_trades` | debentures.com.br (SND) negócios *(no panel row)* | none | personal_use | public | raw_file_cache | tests: test_bondrv.py | gap |
| `cvm_ofertas` | CVM ofertas públicas (Resolução 160) *(no panel row)* | none | allowed | public | raw_file_cache | tests: test_nim.py | gap |
| `us_state_ratings` | Wikipedia (ratings dos estados americanos) *(no panel row)* | none | allowed | public | sqlite_cache | tests: test_muni.py | gap |
| `fxbanks` | Previsões de câmbio de bancos (ING THINK, Scotiabank) *(no panel row)* | none | personal_use | public | sqlite_cache | tests: test_fxbanks.py | gap |
| `industry_stats` | BTS, BCB SGS veículos e ACEA (estatísticas do setor) *(no panel row)* | none | allowed | public | sqlite_cache | tests: test_indstats.py | gap |
| `commsupply` | USGS, USDA PSD, OWID e LME (oferta de commodities) *(no panel row)* | none | allowed | public | sqlite_and_raw_cache | tests: test_commresearch.py | gap |
| `esma_ratings` | ESMA European Rating Platform *(no panel row)* | none | allowed | public | sqlite_cache | tests: test_sovereign_screens.py | gap |
| `sdr_sovcds` | DTCC SDR, CDS soberanos *(no panel row)* | none | allowed | public | sqlite_cache | tests: test_sovereign_screens.py | gap |
| `bnm` | Bank Negara Malaysia (Open API) *(no panel row)* | none | allowed | public | sqlite_cache | tests: test_macro_boards.py | gap |
| `portflows` | Fluxos de carteira (MoF Japão, BCE) *(no panel row)* | none | allowed | public | sqlite_cache | tests: test_macro_boards.py | gap |
| `cbr_survey` | Banco da Rússia (pesquisa monetária) *(no panel row)* | none | allowed | public | sqlite_cache | tests: test_macro_boards.py | gap |
| `muni_debt` | Dívida municipal EUA (CDIAC DebtWatch, Texas BRB, dados abertos de NY, SEC N-PORT) *(no panel row)* | none | allowed | public | sqlite_and_raw_cache | tests: test_muni.py | gap |
| `refinery_events` | Incidentes em refinarias (US Coast Guard NRC, EIA Refinery Capacity Report, 8-K no SEC EDGAR) *(no panel row)* | none | allowed | public | sqlite_and_raw_cache | tests: test_refinery_events.py | gap |
| `wba_sbti` | World Benchmarking Alliance (Social Benchmark) e SBTi (metas de clima) *(no panel row)* | none | personal_use | public | sqlite_cache | tests: test_esg.py | gap |
| `infolink` | InfoLink (preços à vista da cadeia solar) *(no panel row)* | none | personal_use | public | sqlite_cache | tests: test_solarpv.py | gap |
| `muni_offers` | FMSbonds (lista pública de ofertas de munis) *(no panel row)* | none | personal_use | public | sqlite_cache | tests: test_muni.py | gap |
| `eurex` | Eurex (estatísticas do dia) *(no panel row)* | none | personal_use | public | sqlite_cache | tests: test_ratefut.py | gap |
| `muni_calendars` | Calendários de emissões municipais (Ehlers, Fiscal Advisors, Filadélfia) *(no panel row)* | none | personal_use | public | sqlite_cache | tests: test_muni.py | gap |
| `fnet` | B3 Fundos.NET (documentos de FIIs) *(no panel row)* | none | allowed | public | sqlite_cache | tests: test_fiidocs.py | gap |
| `bcb` | Banco Central SGS | none | allowed | public | sqlite_cache | bcb | bcb_sgs |
| `news` | Notícias Brasil | none | personal_use | personal | sqlite_cache | tests: test_newsfeed.py | news_rss |
| `brapi` | brapi | key_optional | allowed | public | sqlite_and_raw_cache | tests: test_brapi_options_hist.py, test_comps_brapi_pro.py, test_market_sources.py | brapi |
| `b3` | B3 COTAHIST (manual) | none | allowed | public | user_import | tests: test_cotahist_screen.py | gap |
| `b3bdi` | B3 Boletim Diário | none | personal_use | public | sqlite_and_raw_cache | tests: test_lending.py, test_debentures.py | b3_bdi |
| `anbima` | ANBIMA debêntures | none | personal_use | public | sqlite_cache | tests: test_debentures.py, test_tesouro.py | anbima |
| `snd` | debentures.com.br (SND) | none | personal_use | public | sqlite_cache | tests: test_debentures.py | snd |
| `fred` | FRED (St. Louis Fed) | key_required | allowed | public | sqlite_cache | fred | fred |
| `edgar` | SEC EDGAR | key_required | allowed | public | raw_file_cache | edgar | sec |
| `tiingo` | Tiingo | key_required | personal_use | public | sqlite_cache | tests: test_market_sources.py | gap |
| `finnhub` | Finnhub | key_required | personal_use | personal | sqlite_cache | gap | gap |
| `alpaca` | Alpaca Market Data | key_required | personal_use | public | memory_only | tests: test_bidask.py | gap |
| `polygon` | Polygon.io (Massive) | key_required | personal_use | public | sqlite_cache | polygon | gap |
| `yahoo` | Yahoo Finance (não oficial) | none | personal_use | public | sqlite_cache | yahoo | yahoo_qs |
| `cboe` | Cboe índices de volatilidade | none | personal_use | public | sqlite_and_raw_cache | tests: test_optionsus.py | cboe |
| `finra_regsho` | FINRA Reg SHO *(no panel row)* | none | personal_use | public | raw_file_cache | tests: test_posfactor.py | gap |
| `edgar_nport` | SEC Form N-PORT *(no panel row)* | key_required | allowed | public | raw_file_cache | tests: test_posfactor.py | gap |
| `fama_french` | Kenneth R. French Data Library *(no panel row)* | none | personal_use | public | raw_file_cache | tests: test_posfactor.py | gap |
| `finra` | FINRA short interest and OTC (ATS) transparency | none | personal_use | public | sqlite_cache | tests: test_lending.py, test_finra_ats.py | finra |
| `finra_trace_api` | FINRA TRACE monthly volume and Query API | key_required | personal_use | never | sqlite_and_raw_cache | tests: test_ratescredit.py | gap |
| `bcb_ifdata` | BCB IF.data *(no panel row)* | none | allowed | public | sqlite_cache | tests: test_ratescredit.py | gap |
| `bls` | BLS (Bureau of Labor Statistics) | key_optional | allowed | public | sqlite_cache | bls | gap |
| `bea` | BEA (Bureau of Economic Analysis) | key_required | allowed | public | sqlite_cache | gap | gap |
| `eia` | EIA (Energy Information Administration) | key_required | allowed | public | sqlite_cache | eia | gap |
| `fiscaldata` | US Treasury FiscalData | none | allowed | public | sqlite_cache | fiscaldata | fiscaldata |
| `cftc` | CFTC Commitments of Traders | none | allowed | public | sqlite_cache | tests: test_cotscreen.py | cftc |
| `worldbank` | Banco Mundial (WDI) | none | allowed | public | sqlite_cache | worldbank | worldbank |
| `dbnomics` | DBnomics | none | allowed | public | sqlite_cache | tests: test_wb_dbn.py | dbnomics |
| `eurostat` | Eurostat | none | allowed | public | sqlite_cache | tests: test_sdmx_agencies.py | eurostat |
| `oecd` | OCDE (SDMX) | none | allowed | public | sqlite_cache | tests: test_sdmx_agencies.py | oecd |
| `bis` | BIS (Banco de Compensações Internacionais) | none | allowed | public | sqlite_cache | tests: test_sdmx_agencies.py | bis |
| `coingecko` | CoinGecko | key_optional | personal_use | public | sqlite_cache | tests: test_market_sources.py | gap |
| `coinbase` | Coinbase Exchange | none | allowed | public | sqlite_cache | crypto_exchanges | coinbase |
| `binance` | Binance | none | allowed | public | sqlite_cache | crypto_exchanges | gap |
| `kraken` | Kraken | none | allowed | public | sqlite_cache | kraken | kraken |
| `defillama` | DefiLlama | none | allowed | public | sqlite_cache | defillama | defillama |
| `altme` | alternative.me Fear & Greed | none | allowed | public | sqlite_cache | altme | altme |
| `kalshi` | Kalshi | none | allowed | public | sqlite_cache | kalshi | kalshi |
| `polymarket` | Polymarket (previsões) | none | allowed | public | sqlite_cache | polymarket | polymarket |
| `pmperps` | Polymarket Perps | none | allowed | public | sqlite_cache | tests: test_perps.py | pmperps |
| `hyperliquid` | Hyperliquid | none | allowed | public | sqlite_cache | hyperliquid | hyperliquid |
| `forexfactory` | ForexFactory (não oficial) | none | personal_use | public | sqlite_cache | forexfactory | forexfactory |
| `tradingview` | TradingView (não oficial) | none | personal_use | public | sqlite_cache | tradingview | tradingview_cal |
| `mospi` | MOSPI (IPC Índia) *(no panel row)* | none | allowed | personal | sqlite_cache | tests: test_wma.py | gap |
| `statjp` | Statistics Bureau of Japan (CPI) *(no panel row)* | none | allowed | personal | sqlite_and_raw_cache | tests: test_wma.py | gap |
| `onsuk` | ONS UK (MM23, preços ao consumidor) *(no panel row)* | none | allowed | personal | sqlite_and_raw_cache | tests: test_wma.py | gap |
| `census_retail` | US Census (varejo MRTS/MARTS) *(no panel row)* | none | allowed | personal | sqlite_and_raw_cache | tests: test_wma.py | gap |
| `spf_philly` | Philadelphia Fed (SPF e Livingston) *(no panel row)* | none | allowed | public | sqlite_cache | tests: test_ecfc.py | gap |
| `ecb_spf` | BCE (SPF e projeções dos especialistas) *(no panel row)* | none | allowed | public | sqlite_cache | tests: test_ecfc.py | gap |
| `oecd_eo` | OCDE (Economic Outlook) *(no panel row)* | none | allowed | public | sqlite_cache | tests: test_ecfc.py | gap |
| `ameco` | Comissão Europeia (AMECO) *(no panel row)* | none | allowed | public | sqlite_and_raw_cache | tests: test_ecfc.py | gap |
| `recession` | NY Fed (modelo de recessão) *(no panel row)* | none | allowed | public | sqlite_cache | tests: test_ecfc.py | gap |
| `oecd_tiva` | OCDE TiVA e comércio de bens (sti-public, BIMTS, IMTS) *(no panel row)* | none | allowed | public | sqlite_cache | tests: test_ectr.py | gap |
| `imf_imts` | FMI IMTS (comércio de bens por parceiro) *(no panel row)* | none | allowed | public | sqlite_cache | tests: test_ectr.py | gap |
| `census_trade` | US Census (comércio de bens por país, country.xlsx) *(no panel row)* | none | allowed | public | sqlite_cache | tests: test_ectr.py | gap |
| `fxstreet` | FXStreet (não oficial) *(no panel row)* | none | personal_use | public | sqlite_cache | tests: test_ecocal.py | gap |
| `umich` | University of Michigan Surveys of Consumers *(no panel row)* | none | personal_use | public | sqlite_and_raw_cache | tests: test_umich.py, test_wes.py | gap |
| `fed_communications` | federalreserve.gov (FOMC statements, minutes, speeches, testimony) *(no panel row)* | none | allowed | public | sqlite_cache | tests: test_fedsent.py | gap |
| `adsblol` | adsb.lol | none | allowed | public | live_stream | tests: test_aircraft.py | adsblol |
| `aisstream` | AISStream | key_required | allowed | public | live_stream | tests: test_vessels.py | gap |
| `opensky` | OpenSky Network | key_required | personal_use | public | live_stream | tests: test_aircraft.py | gap |
| `factset` | FactSet (Overview Report Builder) | key_required | forbidden | never | memory_only | factset | gap |
| `anthropic` | Anthropic (Claude) | key_required | not_applicable | never | sqlite_cache | tests: test_ai.py, test_ai_exposure.py | gap |
| `openai` | OpenAI (GPT) | key_required | not_applicable | never | sqlite_cache | tests: test_ai_openai.py | gap |
| `ecb` | ECB (câmbio de referência e curva de juros) *(no panel row)* | none | allowed | public | sqlite_cache | ecb | ecb |
| `wikipedia_gics` | Wikipedia (GICS do S&P 500) *(no panel row)* | none | allowed | public | sqlite_cache | tests: test_marketmap_us.py | wikipedia_gics |
| `ust` | US Treasury par yield curve *(no panel row)* | none | allowed | public | sqlite_cache | ust | ust |
| `bcb_olinda` | BCB Olinda (PTAX, Focus, leilões) *(no panel row)* | none | allowed | public | sqlite_cache | tests: test_focus.py, test_auctions.py | bcb_focus |
| `bcb_site` | bcb.gov.br (Copom) *(no panel row)* | none | allowed | public | sqlite_cache | tests: test_cbank.py | bcb_site |
| `ibge` | IBGE (calendário de divulgações) *(no panel row)* | none | allowed | public | sqlite_cache | tests: test_econcal.py | ibge |
| `ons` | ONS (carga de energia) *(no panel row)* | none | allowed | public | raw_file_cache | tests: test_altdata.py | gap |
| `anp` | ANP (preços de combustíveis) *(no panel row)* | none | allowed | public | raw_file_cache | tests: test_altdata.py | gap |
| `comexstat` | Comex Stat (MDIC) *(no panel row)* | none | allowed | public | sqlite_cache | tests: test_altdata.py | gap |
| `nyfed` | NY Fed (ACM and Markets API) *(no panel row)* | none | allowed | public | sqlite_and_raw_cache | tests: test_nyfed.py, test_ratescredit.py | nyfed |
| `nefin` | NEFIN-USP (fatores de risco) *(no panel row)* | none | allowed | personal | raw_file_cache | tests: test_nefin.py | nefin |
| `jgb_boe` | MoF Japan e Bank of England (curvas) *(no panel row)* | none | allowed | public | sqlite_cache | tests: test_curves.py | jgb_boe |
| `tesouro_transparente` | Tesouro Transparente (Tesouro Direto) *(no panel row)* | none | allowed | public | raw_file_cache | tests: test_tesouro.py, test_altdata.py | tesouro_transparente |
| `cix` | CIX (índices personalizados) *(no panel row)* | none | not_applicable | personal | sqlite_cache | tests: test_plan_cix.py | gap |
| `b3_listed` | B3 sistemaswebb3 e arquivos (composições, fluxo, liquidez) *(no panel row)* | none | personal_use | public | sqlite_cache | tests: test_members.py, test_liquidity_flow.py | gap |
| `ibge_sidra` | IBGE SIDRA *(no panel row)* | none | allowed | public | sqlite_cache | tests: test_cycles_inflation.py | ibge_sidra |
| `ipea_imf` | IPEADATA e IMF (ECON) *(no panel row)* | none | allowed | public | sqlite_cache | tests: test_ecst.py, test_ratescredit.py | gap |
| `sec_search` | SEC full-text search e feeds (M&A, alertas, eventos) *(no panel row)* | none | allowed | public | sqlite_cache | tests: test_events.py | gap |
| `krns_misc` | KRNS (logística, notícias, tendências) *(no panel row)* | none | personal_use | public | sqlite_cache | gap | gap |
| `owid` | Our World in Data (grapher) *(no panel row)* | none | allowed | public | raw_file_cache | tests: test_bnef.py | owid |
| `ember` | Ember (monthly generation, European prices) *(no panel row)* | none | allowed | public | sqlite_cache | tests: test_bnef.py | gap |
| `ccee` | CCEE (PLD horário) *(no panel row)* | none | allowed | public | sqlite_cache | tests: test_bnef.py | gap |
| `aneel` | ANEEL (SIGA) *(no panel row)* | none | allowed | public | sqlite_cache | tests: test_bnef.py | gap |
| `ons_power` | ONS (reservatórios, CMO, balanço, cortes) *(no panel row)* | none | allowed | public | sqlite_and_raw_cache | tests: test_bnef.py | gap |
| `eia_outlook` | EIA outlooks (STEO, AEO) *(no panel row)* | none | allowed | public | sqlite_cache | tests: test_bnef.py | gap |
| `bi_research` | BI research feeds and podcasts *(no panel row)* | none | personal_use | public | sqlite_cache | tests: test_bi.py | gap |
| `ice_futures` | ICE (páginas públicas de futuros) *(no panel row)* | none | personal_use | public | sqlite_cache | tests: test_commcurve.py | ice_futures |
| `entsog` | ENTSOG Transparency Platform *(no panel row)* | none | allowed | public | sqlite_cache | tests: test_gasflows.py | entsog |
| `eia_bulk` | EIA (bulk e planilhas, sem chave) *(no panel row)* | none | allowed | public | sqlite_and_raw_cache | tests: test_gasflows.py, test_datasets.py | gap |
| `comtrade` | UN Comtrade (prévia pública) *(no panel row)* | none | allowed | public | sqlite_cache | tests: test_gasflows.py | comtrade |
| `comexdest` | Comex Stat por país *(no panel row)* | none | allowed | public | sqlite_cache | tests: test_gasflows.py | gap |
| `energycharts` | energy-charts.info e Elexon *(no panel row)* | none | allowed | public | sqlite_cache | tests: test_gasflows.py | energycharts |
| `estatgas` | Eurostat (gás) *(no panel row)* | none | allowed | public | sqlite_cache | tests: test_gasflows.py | estatgas |
| `jodi` | JODI *(no panel row)* | none | allowed | public | sqlite_and_raw_cache | tests: test_datasets.py | gap |
| `usda_psd` | USDA FAS PSD *(no panel row)* | none | allowed | public | sqlite_and_raw_cache | tests: test_datasets.py | gap |
| `wbpink` | Banco Mundial (Pink Sheet) *(no panel row)* | none | allowed | public | sqlite_and_raw_cache | tests: test_datasets.py | gap |
| `damodaran` | Damodaran Online (NYU Stern) *(no panel row)* | none | personal_use | public | raw_file_cache | tests: test_gmm.py | damodaran |
| `imfweo` | FMI (WEO DataMapper) *(no panel row)* | none | allowed | public | sqlite_cache | tests: test_datasets.py | imfweo |
| `eexeua` | EEX (leilões de EUA) *(no panel row)* | none | personal_use | public | sqlite_and_raw_cache | tests: test_datasets.py | gap |
| `gscpi` | NY Fed (GSCPI) *(no panel row)* | none | allowed | public | sqlite_and_raw_cache | tests: test_datasets.py | gscpi |
| `fxfeeds` | Cotações de câmbio ao vivo e fixings *(no panel row)* | none | personal_use | public | sqlite_cache | tests: test_fx_screens.py | fxfeeds |
| `fxsurveys` | Pesquisas e projeções de câmbio (BCE, BCRA, OCDE, FMI) *(no panel row)* | none | allowed | public | sqlite_cache | tests: test_fx_screens.py | gap |
| `etf_options` | Opções de ETFs (Cboe → Yahoo → Nasdaq) *(no panel row)* | none | personal_use | public | sqlite_cache | tests: test_fx_screens.py | etf_options |
| `sovereign_ratings` | Ratings soberanos (Wikipedia, countryeconomy.com) *(no panel row)* | none | personal_use | public | sqlite_cache | tests: test_fx_screens.py | sovereign_ratings |
| `dtcc_sdr` | DTCC SDR (divulgação pública CFTC/SEC) *(no panel row)* | none | allowed | public | sqlite_cache | tests: test_sdr.py | gap |
| `ofac` | OFAC Sanctions List Service *(no panel row)* | none | allowed | public | raw_file_cache | tests: test_wsboards.py | ofac |
| `ishares_ca` | iShares Canada (carteiras de ETF) *(no panel row)* | none | personal_use | public | raw_file_cache | tests: test_wsboards.py | ishares_ca |
| `bidask` | Bid / ask do cabeçalho (Coinbase, AwesomeAPI, Hyperliquid) *(no panel row)* | none | personal_use | public | memory_only | tests: test_bidask.py | bidask |
| `world_news` | Imprensa internacional e opinião (RSS: TOP / FIRS) *(no panel row)* | none | personal_use | public | sqlite_cache | tests: test_newspages.py | world_news |
| `gdelt` | GDELT DOC 2.0 | none | personal_use | public | sqlite_cache | tests: test_dg5_sources.py | gdelt |
| `deribit` | Deribit (opções e vol cripto) | none | allowed | public | sqlite_cache | tests: test_dg5_sources.py | deribit |
| `wikimedia` | Wikimedia Pageviews | none | allowed | public | sqlite_cache | tests: test_dg5_sources.py, test_altd_sources.py | wikimedia |
| `stocktwits` | StockTwits | none | personal_use | public | sqlite_cache | stocktwits | stocktwits |
| `apewisdom` | ApeWisdom | none | personal_use | public | sqlite_cache | apewisdom | apewisdom |
| `mt5` | MetaTrader 5 da corretora (B3 tempo real) | none | personal_use | public | memory_only | tests: test_mt5feed.py | gap |
| `susep_ses` | SUSEP SES (Estatísticas de Seguros) *(no panel row)* | none | allowed | public | sqlite_cache | tests: test_sectorkpi.py | gap |
| `anac_air` | ANAC (Dados Estatísticos do Transporte Aéreo) *(no panel row)* | none | allowed | public | sqlite_cache | tests: test_sectorkpi.py | gap |
| `ans_benef` | ANS (Beneficiários por Operadora) *(no panel row)* | none | allowed | public | sqlite_cache | tests: test_sectorkpi.py | gap |
| `anatel_acessos` | ANATEL (Acessos Móveis e Banda Larga Fixa) *(no panel row)* | none | allowed | public | sqlite_cache | tests: test_sectorkpi.py | gap |
| `anp_prod` | ANP (Produção de Petróleo e Gás por Campo/Concessionário) *(no panel row)* | none | allowed | public | sqlite_cache | tests: test_sectorkpi.py | gap |
| `conab_safras` | CONAB (Série Histórica de Safras de Grãos) *(no panel row)* | none | allowed | public | sqlite_cache | tests: test_sectorkpi.py | gap |
| `antt_siade` | ANTT SIADE (Produção Ferroviária por Origem e Destino) *(no panel row)* | none | allowed | never | none | tests: test_lab_data.py | gap |
| `usda_wasde` | USDA WASDE (CSV mensal) e PSD de café, açúcar e carnes *(no panel row)* | none | allowed | public | sqlite_and_raw_cache | tests: test_agri.py | gap |
| `conab_surveys` | CONAB (levantamentos de safra, balanço e preços por UF) *(no panel row)* | none | allowed | public | sqlite_and_raw_cache | tests: test_agri.py | gap |
| `ibge_lspa` | IBGE SIDRA (LSPA, tabela 6588) *(no panel row)* | none | allowed | public | sqlite_cache | tests: test_agri.py | gap |
| `usda_ams` | USDA AMS (Grain Transportation, agtransport.usda.gov) *(no panel row)* | none | allowed | public | sqlite_cache | tests: test_barge.py | gap |
| `cbank_fixings` | Fixings de bancos centrais (BoC, Norges, Riksbank, NBP, BoE, PBoC/CFETS, TCMB, BoI, CNB, BNR, BNM, BCRA, BanRep, BCCh, BCRP) *(no panel row)* | none | allowed | public | sqlite_cache | tests: test_fxfix.py | gap |
| `openfigi` | OpenFIGI mapping API | key_optional | allowed | public | sqlite_cache | tests: test_dg4_ids.py | gap |
| `gleif` | GLEIF API (LEI) *(no panel row)* | none | allowed | public | sqlite_cache | tests: test_dg4_ids.py | gap |
| `cnpj_rf` | Receita Federal - Dados Abertos CNPJ *(no panel row)* | none | allowed | public | raw_file_cache | tests: test_dg4_cnpj.py | gap |
| `transparencia` | Portal da Transparencia (CGU) - API de dados | key_required | allowed | public | sqlite_cache | tests: test_dg4_govc.py | gap |
| `pncp` | PNCP - Portal Nacional de Contratacoes Publicas (busca) *(no panel row)* | none | allowed | public | sqlite_cache | tests: test_dg4_govc.py | gap |
| `climatetrace` | Climate TRACE API (beta) *(no panel row)* | none | allowed | public | sqlite_cache | tests: test_dg4_co2.py | gap |
| `tsstore_collector` | TSSTORE (coletor local de séries / local time-series collector) *(no panel row)* | none | personal_use | personal | timeseries_store | tests: test_tsstore.py | gap |
| `regs` | Regulatory feeds (REGS) | none | personal_use | public | sqlite_cache | tests: test_regs.py, test_regs_brief.py, test_regs_classify.py, test_regfeeds_br.py, test_regfeeds_amer.py, test_regfeeds_eu.py, test_regfeeds_apac.py | gap |
| `carts` | Chicago Fed CARTS (varejo semanal) *(no panel row)* | none | personal_use | public | sqlite_cache | tests: test_spend_sources.py, test_spend.py | carts |
| `stone_ivs` | Stone Índice do Varejo (IVS e Abrasel-Stone) *(no panel row)* | none | personal_use | public | sqlite_cache | tests: test_spend_sources.py, test_spend.py | stone_ivs |
| `ibge_pmc` | IBGE PMC por atividade (SIDRA) *(no panel row)* | none | allowed | public | sqlite_cache | tests: test_spend_sources.py, test_spend.py | gap |
| `bcb_pix` | BCB Pix por CNAE do recebedor (Olinda) *(no panel row)* | none | allowed | public | sqlite_cache | tests: test_spend_sources.py, test_spend.py | gap |
| `nyfed_ehi` | NY Fed EHI (gasto por faixa de renda) *(no panel row)* | none | allowed | public | sqlite_cache | tests: test_spend_sources.py, test_spend.py | gap |
| `tranco` | Tranco (domain popularity rank) *(no panel row)* | none | personal_use | public | sqlite_cache | tests: test_altd_sources.py, test_altd_capture.py | tranco |
| `gtrends` | Google Trends (unofficial web API) *(no panel row)* | none | personal_use | public | sqlite_cache | tests: test_altd_sources.py | gap |
| `appstores` | App stores (iTunes RSS charts, iTunes lookup, Google Play page) *(no panel row)* | none | personal_use | public | sqlite_cache | tests: test_altd_sources.py, test_altd_capture.py | itunes_rss |
| `alltheplaces` | All the Places (store-locator listings) *(no panel row)* | none | personal_use | public | sqlite_cache | tests: test_altd_sources.py, test_altd_capture.py | atp_latest |

## CVM Dados Abertos (`cvm`)

- **Kind**: filings; SOURCES panel connector
- **Endpoints**: `https://dados.cvm.gov.br/dados/CIA_ABERTA`, `https://dados.cvm.gov.br/dados`
- **Auth**: none — open data, no credential
- **Coverage**: Listed companies: registry, tickers (FCA), DFP/ITR statements (CON), IPE filings, corporate-events form; investment funds (daily reports, portfolios); FII quarterly informe (results, buildings, assets) and monthly balance lines
- **Delay**: scheduled — files are republished by CVM; a filing shows once CVM's next export contains it (lag not measured) (basis: unverified)
- **Revisions**: VERSAO column: every resubmission is stored as its own version; periods() uses the highest version and sets restated when any column's versao > 1 (code)
- **Automatic fallback**: none — none: CVM is the only open source for DFP/ITR; the UI reports the failure
- **Manual alternatives**: none
- **Cache**: 15min `sources/ipe_feed.py:TTL` (ttl); 12h `sources/cvm_funds.py:LISTING_TTL` (ttl); 1d `sources/cvm_fii_trim.py:TTL` (ttl); yearly DFP/ITR zips: 1 day for the current and previous year, 30 days older (cvm._doc_zip, inline); cadastro 7 days; parsed facts live in sqlite (fundamental_fact)
- **Rate limits**: none documented
- **Storage / export / ASK**: sqlite_and_raw_cache / allowed / public — ODbL: cite the source (connectors licence)
- **Declared exceptions**: none
- **Declared gaps**: none
- **Routes checked against ai_exposure**: `^/api/fin/([A-Za-z0-9._^=\-]+)$`
- **Fixtures**: `cvm` (success, empty, revision, error)
- **Canary**: `cvm_cad`
- **Unverified**: delay

## Feeds de imprensa dos bancos centrais (`cbfeeds`)

- **Kind**: news; read by the worker, no SOURCES panel row
- **Endpoints**: `https://www.federalreserve.gov/feeds/press_monetary.xml`, `https://www.ecb.europa.eu/rss/press.html`, `https://www.bankofengland.co.uk/rss/news`, `https://www.boj.or.jp/en/rss/whatsnew.xml`, `https://www.bankofcanada.ca/content_type/press-releases/feed/`, `https://www.snb.ch/public/en/rss/pressrel`, `https://www.rba.gov.au/rss/rss-cb-media-releases.xml`, `https://www.cbr.ru/rss/RssPress`, `https://www.rbi.org.in/pressreleases_rss.xml`, `https://www.cbr.ru/eng/press/keypr/`, `https://www.pbc.gov.cn/en/3688006/index.html`
- **Auth**: none — public RSS feeds
- **Coverage**: title, link and date of each central bank's monetary policy releases (PBoC from its English home page)
- **Delay**: irregular — published with the release (basis: code)
- **Revisions**: the list is replaced on each read
- **Automatic fallback**: none — none: the panel links the bank's page
- **Manual alternatives**: none
- **Cache**: 1h `sources/cbfeeds.py:TTL` (ttl)
- **Rate limits**: none documented
- **Storage / export / ASK**: sqlite_cache / allowed / public — titles and links only
- **Declared exceptions**: none
- **Declared gaps**: none
- **Routes checked against ai_exposure**: `^/api/cbrt/([A-Za-z]+)$`
- **Fixtures**: none; older tests: test_cbank_panels.py; gap: inline RSS in test_cbank_panels.py
- **Canary**: none — no canary yet
- **Unverified**: nothing flagged

## Federal Reserve (projeções SEP) (`fedsep`)

- **Kind**: macro; read by the worker, no SOURCES panel row
- **Endpoints**: `https://www.federalreserve.gov/monetarypolicy/fomcprojtabl`
- **Auth**: none — public page
- **Coverage**: FOMC Summary of Economic Projections: medians, ranges and the dot plot of the latest round
- **Delay**: scheduled — four times a year with the FOMC statement (basis: docs)
- **Revisions**: a published round does not change
- **Automatic fallback**: none — none
- **Manual alternatives**: none
- **Cache**: 30d `sources/fedsep.py:TTL` (ttl)
- **Rate limits**: none documented
- **Storage / export / ASK**: sqlite_cache / allowed / public — US government work
- **Declared exceptions**: none
- **Declared gaps**: none
- **Routes checked against ai_exposure**: `^/api/foms/dots$`
- **Fixtures**: none; older tests: test_cbank_panels.py; gap: inline page in test_cbank_panels.py
- **Canary**: none — no canary yet
- **Unverified**: nothing flagged

## ifo Institute (clima de negócios) (`ifo`)

- **Kind**: macro; read by the worker, no SOURCES panel row
- **Endpoints**: `https://www.ifo.de/sites/default/files/secure/timeseries/gsk-e-{ym}.xlsx`
- **Auth**: none — public spreadsheet
- **Coverage**: ifo Business Climate Germany: climate, situation and expectations, monthly since 2005
- **Delay**: scheduled — monthly, late in the reference month (basis: docs)
- **Revisions**: the file is replaced whole each month
- **Automatic fallback**: none — none: an older monthly file is used when the current one is not published
- **Manual alternatives**: none
- **Cache**: 12h `sources/ifo.py:TTL` (ttl)
- **Rate limits**: none documented
- **Storage / export / ASK**: sqlite_cache / allowed / public — attribution: ifo Institute
- **Declared exceptions**: none
- **Declared gaps**: none
- **Routes checked against ai_exposure**: `^/api/bizsurvey$`
- **Fixtures**: none; older tests: test_country_panels.py; gap: cells built in test_country_panels.py
- **Canary**: none — no canary yet
- **Unverified**: nothing flagged

## Damodaran Online (prêmio de risco) (`damodaran_erp`)

- **Kind**: macro; read by the worker, no SOURCES panel row
- **Endpoints**: `https://pages.stern.nyu.edu/~adamodar/New_Home_Page/datafile/histimpl.html`
- **Auth**: none — public spreadsheet and page
- **Coverage**: equity and country risk premium per country and the implied S&P 500 premium per year since 1960
- **Delay**: scheduled — updated once or twice a year (basis: code)
- **Revisions**: the files are replaced whole
- **Automatic fallback**: none — none: a stale copy is used when the refresh fails
- **Manual alternatives**: none
- **Cache**: 7d `sources/damodaran.py:TTL` (ttl)
- **Rate limits**: none documented
- **Storage / export / ASK**: sqlite_and_raw_cache / personal_use / public — dados públicos de Aswath Damodaran (NYU Stern) — uso pessoal, citar a fonte
- **Declared exceptions**: none
- **Declared gaps**: none
- **Routes checked against ai_exposure**: `^/api/eqrp$`
- **Fixtures**: none; older tests: test_country_panels.py; gap: cells and page built in test_country_panels.py
- **Canary**: none — none of its own: the damodaran check covers the shared spreadsheet
- **Unverified**: nothing flagged

## Tesouro dos EUA (TIC) (`tic`)

- **Kind**: macro; read by the worker, no SOURCES panel row
- **Endpoints**: `https://ticdata.treasury.gov/resource-center/data-chart-center/tic/Documents`
- **Auth**: none — public text files
- **Coverage**: foreign holders of Treasuries and long-term portfolio positions and flows by country, monthly
- **Delay**: scheduled — about two months after the reference month (basis: docs)
- **Revisions**: the files are replaced whole and revise earlier months
- **Automatic fallback**: none — none
- **Manual alternatives**: none
- **Cache**: 1d `sources/tic.py:TTL` (ttl)
- **Rate limits**: none documented
- **Storage / export / ASK**: sqlite_cache / allowed / public — US government work
- **Declared exceptions**: none
- **Declared gaps**: none
- **Routes checked against ai_exposure**: `^/api/wfii$`, `^/api/wfii/country$`
- **Fixtures**: none; older tests: test_flows_forecasts.py; gap: inline tables in test_flows_forecasts.py
- **Canary**: none — no canary yet
- **Unverified**: nothing flagged

## Banco Mundial (Commodity Markets Outlook) (`wbcmo`)

- **Kind**: macro; read by the worker, no SOURCES panel row
- **Endpoints**: `https://www.worldbank.org/en/research/commodity-markets`
- **Auth**: none — public PDF
- **Coverage**: annual price forecasts of about 46 commodities and 16 indexes, with the previous round
- **Delay**: scheduled — April and October (basis: code)
- **Revisions**: each round replaces the table; the previous round's figures are kept in it
- **Automatic fallback**: none — none
- **Manual alternatives**: none
- **Cache**: 7d `sources/wbcmo.py:TTL` (ttl)
- **Rate limits**: none documented
- **Storage / export / ASK**: sqlite_and_raw_cache / allowed / public — CC BY 4.0
- **Declared exceptions**: none
- **Declared gaps**: none
- **Routes checked against ai_exposure**: `^/api/cpfc$`
- **Fixtures**: none; older tests: test_flows_forecasts.py; gap: positioned text built in test_flows_forecasts.py
- **Canary**: none — no canary yet
- **Unverified**: nothing flagged

## Overnight RFR administrators (NY Fed, ECB, BoE, BoJ, SNB, BoC) (`rfr_feeds`)

- **Kind**: market_data; read by the worker, no SOURCES panel row
- **Endpoints**: `https://markets.newyorkfed.org/api/rates/`, `https://data-api.ecb.europa.eu/service/data/`, `https://www.bankofengland.co.uk/boeapps/database/`, `https://www.stat-search.boj.or.jp/api/v1/`, `https://data.snb.ch/api/cube/`, `https://www.bankofcanada.ca/valet/`, `https://home.treasury.gov/resource-center/data-chart-center/interest-rates/daily-treasury-rates.csv/`, `https://data-api.ecb.europa.eu/service/data/EST/`, `https://data-api.ecb.europa.eu/service/data/FM/`, `https://www.anbima.com.br/informacoes/ima/arqs/ima_completo.txt`, `https://www.jpx.co.jp/english/markets/derivatives/settlement-price/`
- **Auth**: none — keyless public APIs
- **Coverage**: SOFR/EFFR/OBFR/TGCR/BGCR/SOFR averages, €STR + DFR, SONIA + Bank Rate, TONA, SARON + SNB rate, CORRA + target, CA 2Y/10Y
- **Delay**: eod — daily fixing (basis: unverified)
- **Revisions**: fixings can be republished the same day
- **Automatic fallback**: none — no automatic fallback
- **Manual alternatives**: `fred`
- **Cache**: 3h `rfr.py:TTL` (ttl)
- **Rate limits**: none documented
- **Storage / export / ASK**: sqlite_cache / allowed / public — dados públicos
- **Declared exceptions**: none
- **Declared gaps**: none
- **Routes checked against ai_exposure**: `^/api/rfr$`, `^/api/rfr/history$`, `^/api/rfr/mm$`, `^/api/rfr/term$`, `^/api/rfr/bills$`, `^/api/rfr/em$`, `^/api/ilbe$`, `^/api/ilbe/indices$`, `^/api/ratefut$`
- **Fixtures**: none; older tests: test_rfr.py; gap: parsers tested on trimmed samples; routes in fixtures mode
- **Canary**: none — no canary yet
- **Unverified**: delay

## Energia (EIA, ONS, ANP, NRC, NOAA, NASA, UNFCCC) (`energyfeeds`)

- **Kind**: alt; read by the worker, no SOURCES panel row
- **Endpoints**: `https://www.eia.gov/dnav/`, `https://www.eia.gov/electricity/wholesale/`, `https://www.eia.gov/totalenergy/data/browser/csv.php`, `https://ons-aws-prod-opendata.s3.amazonaws.com/dataset/`, `https://www.gov.br/anp/pt-br/centrais-de-conteudo/dados-abertos/`, `https://www.nrc.gov/reading-rm/doc-collections/event-status/reactor-status/`, `https://www.nhc.noaa.gov/CurrentStorms.json`, `https://eonet.gsfc.nasa.gov/api/v3/events`, `https://cdm.unfccc.int/Statistics/Public/files/`
- **Auth**: none — public files
- **Coverage**: energy spot prices, weekly petroleum and gas statistics, ICE power hubs, reactor status, cyclones and natural events, ONS CVU and interruptions, ANP refining and biofuels, CDM projects (NRGP, DOE, ELXN, CARX, OPEC, BIOM, STORM)
- **Delay**: scheduled — each publisher's release calendar, from 30 min (NHC) to monthly (basis: code)
- **Revisions**: files are replaced whole: the cache takes the revised history
- **Automatic fallback**: none — none; the last cached answer is served marked stale
- **Manual alternatives**: none
- **Cache**: none declared; TTLs inline in energyfeeds.py (30 min to 7 days)
- **Rate limits**: none documented
- **Storage / export / ASK**: sqlite_and_raw_cache / allowed / public — dados públicos de órgãos oficiais
- **Declared exceptions**: none
- **Declared gaps**: none
- **Routes checked against ai_exposure**: `^/api/nrgp/spot$`, `^/api/doe/petroleum$`, `^/api/elxn/outages$`, `^/api/storm$`
- **Fixtures**: none; older tests: test_energyfeeds.py; gap: fixtures mode and workbooks built inside test_energyfeeds.py
- **Canary**: none — no canary yet
- **Unverified**: nothing flagged

## Energia física (EIA diário, National Gas, Alberta, B3 CBIO, ICE, DOE GNL, Dallas Fed, BCE SPF) (`energymkts`)

- **Kind**: market_data; read by the worker, no SOURCES panel row
- **Endpoints**: `https://www.eia.gov/todayinenergy/prices.php`, `https://www.eia.gov/coal/markets/coal_markets_json.php`, `https://data.nationalgas.com/api/find-gas-data-download`, `https://api.economicdata.alberta.ca/data`, `https://sistemaswebb3-balcao.b3.com.br/historicalSeriesProxy/historicalSeriesCall/`, `https://www.energy.gov/hgeo/articles/`, `https://www.dallasfed.org/research/surveys/des`, `https://www.ecb.europa.eu/stats/prices/indic/forecast/shared/files/SPF_individual_forecasts.zip`
- **Auth**: none — public pages and files, no key
- **Coverage**: spot crude, products and next-day gas and power by US region, British gas SAP, US weekly coal by basin, WCS, CBIO trades and stock, ICE API2 and RIN settlements, US LNG cargoes, producers' and forecasters' oil price expectations, STEO balance, API/EIA/rig releases with consensus (NRGP, DOE, BIOM, CPFC)
- **Delay**: scheduled — daily pages the next day; weekly files weekly; LNG cargoes about three months late; surveys quarterly (basis: code)
- **Revisions**: pages and files are replaced whole; the daily readings kept in kv are overwritten by day
- **Automatic fallback**: none — none; the last cached answer is served marked stale
- **Manual alternatives**: none
- **Cache**: none declared; TTLs inline in energymkts.py (2 h to 30 days)
- **Rate limits**: B3 answers an empty body to requests in quick succession; code gaps `B3 CBIO` 2.0s
- **Storage / export / ASK**: sqlite_and_raw_cache / personal_use / public — órgãos oficiais; CBIO (B3) e ICE só para uso pessoal, sem redistribuição
- **Declared exceptions**: none
- **Declared gaps**: none
- **Routes checked against ai_exposure**: `^/api/nrgp/hubs$`, `^/api/biom/credits$`, `^/api/doe/lng$`
- **Fixtures**: none; older tests: test_energymkts.py; gap: fixtures mode and trimmed samples inside test_energymkts.py
- **Canary**: none — no canary yet
- **Unverified**: nothing flagged

## Preços horários por operador (CAISO, MISO, ISO-NE, NYISO, PJM, energy-charts) (`isoprices`)

- **Kind**: market_data; read by the worker, no SOURCES panel row
- **Endpoints**: `https://docs.misoenergy.org/marketreports/`, `https://www.iso-ne.com/histRpts/da-lmp/`, `https://mis.nyiso.com/public/csv/damlbmp/`, `https://api.pjm.com/api/v1/da_hrl_lmps`, `https://api.energy-charts.info/price`
- **Auth**: key_optional — public files; PJM needs a free Data Miner 2 key (PJM_API_KEY)
- **Coverage**: hourly day-ahead prices by hub or zone (ELXN ISO); NYISO and PJM not checked live, ERCOT and SPP absent
- **Delay**: scheduled — day-ahead results are published the day before delivery (basis: docs)
- **Revisions**: a published day is kept; past days cached 7 days
- **Automatic fallback**: none — none; an operator or zone that fails is listed as an error
- **Manual alternatives**: none
- **Cache**: 6h `sources/isoprices.py:TTL` (ttl); 7d `sources/isoprices.py:TTL_PAST` (ttl)
- **Rate limits**: OASIS and energy-charts answer 429 to bursts; code gaps `CAISO OASIS` 5.0s, `energy-charts.info` 2.0s
- **Storage / export / ASK**: sqlite_cache / allowed / public — arquivos públicos dos operadores; CC BY 4.0 (energy-charts)
- **Declared exceptions**: none
- **Declared gaps**: none
- **Routes checked against ai_exposure**: `^/api/elxn/iso$`
- **Fixtures**: none; older tests: test_isoprices.py; gap: fixtures mode and samples inside test_isoprices.py
- **Canary**: none — no canary yet
- **Unverified**: nothing flagged

## ONS disponibilidade e intercâmbio; EIA-930 (`gridfeeds`)

- **Kind**: alt; read by the worker, no SOURCES panel row
- **Endpoints**: `https://ons-aws-prod-opendata.s3.amazonaws.com/dataset/`, `https://www.eia.gov/electricity/gridmonitor/sixMonthFiles/`
- **Auth**: none — public files
- **Coverage**: hourly plant availability and subsystem interchange (Brazil); balancing-authority balance (US) (FLSW, UOUT)
- **Delay**: scheduled — ONS daily files; EIA-930 half-year file updated daily (basis: docs)
- **Revisions**: files are replaced whole: the cache takes the revised history
- **Automatic fallback**: none — none; the last cached answer is served marked stale
- **Manual alternatives**: none
- **Cache**: 6h `sources/gridfeeds.py:TTL` (ttl)
- **Rate limits**: none documented
- **Storage / export / ASK**: sqlite_and_raw_cache / allowed / public — dados públicos
- **Declared exceptions**: none
- **Declared gaps**: none
- **Routes checked against ai_exposure**: `^/api/flsw/br$`, `^/api/flsw/us$`, `^/api/elxn/avail$`
- **Fixtures**: none; older tests: test_gridfeeds.py; gap: fixtures mode and samples inside test_gridfeeds.py
- **Canary**: none — no canary yet
- **Unverified**: nothing flagged

## Carbono: ICAP, Berkeley VROD, tokens BCT/NCT (`carbonfeeds`)

- **Kind**: alt; read by the worker, no SOURCES panel row
- **Endpoints**: `https://allowancepriceexplorer.icapcarbonaction.com/api/systems`, `https://gspp.berkeley.edu/`, `https://api.coingecko.com/api/v3/coins/markets`
- **Auth**: none — public files and open APIs
- **Coverage**: emissions trading systems and allowance prices, voluntary registry projects and credits (CARX, ENVR)
- **Delay**: irregular — ICAP and Berkeley update every few months (basis: docs)
- **Revisions**: files are replaced whole
- **Automatic fallback**: none — none; the last cached answer is served marked stale
- **Manual alternatives**: none
- **Cache**: none declared; TTLs inline in carbonfeeds.py (6 h tokens, 1 day ICAP, 7 days VROD)
- **Rate limits**: none documented
- **Storage / export / ASK**: sqlite_and_raw_cache / personal_use / public — uso pessoal; citar ICAP e Berkeley Carbon Trading Project
- **Declared exceptions**: none
- **Declared gaps**: none
- **Routes checked against ai_exposure**: `^/api/carx/markets$`, `^/api/carx/voluntary$`
- **Fixtures**: none; older tests: test_carbonfeeds.py; gap: fixtures mode and samples inside test_carbonfeeds.py
- **Canary**: none — no canary yet
- **Unverified**: nothing flagged

## EPA GHGRP (emissões por instalação) (`ghgrp`)

- **Kind**: filings; read by the worker, no SOURCES panel row
- **Endpoints**: `https://data.epa.gov/efservice`
- **Auth**: none — open API
- **Coverage**: US facilities above the reporting threshold, with parent companies (EMIT, ESG, GCAS)
- **Delay**: scheduled — one reporting year, published the following autumn (basis: docs)
- **Revisions**: EPA can restate a year
- **Automatic fallback**: none — none
- **Manual alternatives**: none
- **Cache**: 30d `sources/ghgrp.py:TTL` (ttl)
- **Rate limits**: none documented
- **Storage / export / ASK**: sqlite_cache / allowed / public — dados públicos do governo dos EUA
- **Declared exceptions**: none
- **Declared gaps**: none
- **Routes checked against ai_exposure**: `^/api/emit$`
- **Fixtures**: none; older tests: test_emissions.py; gap: fixtures mode (3 facilities)
- **Canary**: none — no canary yet
- **Unverified**: nothing flagged

## NHC previsão (ArcGIS) e WRI Global Power Plant Database (`geoassets`)

- **Kind**: alt; read by the worker, no SOURCES panel row
- **Endpoints**: `https://mapservices.weather.noaa.gov/tropical/rest/services/tropical/NHC_tropical_weather_summary/MapServer/5/query`, `https://raw.githubusercontent.com/wri/global-power-plant-database/master/output_database/global_power_plant_database.csv`
- **Auth**: none — open data
- **Coverage**: cyclone forecast positions; geolocated power plants of 300 MW or more (STORM, GCAS)
- **Delay**: scheduled — NHC advisories every few hours; the WRI database stops in 2021 (basis: docs)
- **Revisions**: NHC replaces each advisory; WRI is no longer updated
- **Automatic fallback**: none — none
- **Manual alternatives**: none
- **Cache**: none declared; TTLs inline in geoassets.py (30 min NHC, 30 days WRI)
- **Rate limits**: none documented
- **Storage / export / ASK**: sqlite_and_raw_cache / allowed / public — NOAA domínio público; WRI CC BY 4.0
- **Declared exceptions**: none
- **Declared gaps**: none
- **Routes checked against ai_exposure**: `^/api/gcas$`
- **Fixtures**: none; older tests: test_stormwatch.py; gap: fixtures mode; NHC parser not checked with a live storm
- **Canary**: none — no canary yet
- **Unverified**: nothing flagged

## ANBIMA títulos públicos (mercado secundário) (`anbima_tpf`)

- **Kind**: market_data; read by the worker, no SOURCES panel row
- **Endpoints**: `https://www.anbima.com.br/informacoes/merc-sec/arqs/ms{yymmdd}.txt`
- **Auth**: none — public file
- **Coverage**: Indicative, buy and sell rates, PU, std and intervals of every Brazilian government bond, last business days
- **Delay**: eod — published after the close; walks back up to 10 business days (basis: code)
- **Revisions**: a published day does not change (unverified)
- **Automatic fallback**: none — none
- **Manual alternatives**: none
- **Cache**: 6h `sources/anbima_tpf.py:TTL` (ttl)
- **Rate limits**: none documented
- **Storage / export / ASK**: raw_file_cache / personal_use / public — dados públicos ANBIMA
- **Declared exceptions**: none
- **Declared gaps**: none
- **Routes checked against ai_exposure**: `^/api/pxam$`, `^/api/bondrv/credit$`
- **Fixtures**: none; older tests: test_pxam.py; gap: inline FIXTURE in sources/anbima_tpf.py
- **Canary**: none — no canary yet
- **Unverified**: revision

## debentures.com.br (SND) negócios (`snd_trades`)

- **Kind**: market_data; read by the worker, no SOURCES panel row
- **Endpoints**: `https://www.debentures.com.br/exploreosnd/consultaadados/mercadosecundario/precosdenegociacao_e.asp`
- **Auth**: none — public site
- **Coverage**: Daily secondary-market debenture trades per bond: quantity, trades, min/avg/max PU
- **Delay**: eod — next business day; walks back up to 8 days (basis: code)
- **Revisions**: a published day may be corrected (unverified)
- **Automatic fallback**: none — none
- **Manual alternatives**: none
- **Cache**: 6h `sources/snd_trades.py:TTL` (ttl)
- **Rate limits**: none documented
- **Storage / export / ASK**: raw_file_cache / personal_use / public — dados públicos SND
- **Declared exceptions**: none
- **Declared gaps**: none
- **Routes checked against ai_exposure**: `^/api/bondrv/active$`
- **Fixtures**: none; older tests: test_bondrv.py; gap: inline FIXTURE in sources/snd_trades.py
- **Canary**: none — no canary yet
- **Unverified**: revision

## CVM ofertas públicas (Resolução 160) (`cvm_ofertas`)

- **Kind**: filings; read by the worker, no SOURCES panel row
- **Endpoints**: `https://dados.cvm.gov.br/dados/OFERTA/DISTRIB/DADOS/oferta_distribuicao.zip`
- **Auth**: none — open data
- **Coverage**: Public offering registration requests: issuer, security, amount registered, rite, audience, lead manager
- **Delay**: scheduled — open-data file refreshed daily (unverified) (basis: unverified)
- **Revisions**: status and dates change as offerings progress
- **Automatic fallback**: none — none
- **Manual alternatives**: none
- **Cache**: 12h `sources/cvm_ofertas.py:TTL` (ttl)
- **Rate limits**: none documented
- **Storage / export / ASK**: raw_file_cache / allowed / public — dados abertos CVM
- **Declared exceptions**: none
- **Declared gaps**: none
- **Routes checked against ai_exposure**: `^/api/nim$`
- **Fixtures**: none; older tests: test_nim.py; gap: synthetic rows in sources/cvm_ofertas.py
- **Canary**: none — no canary yet
- **Unverified**: delay

## Wikipedia (ratings dos estados americanos) (`us_state_ratings`)

- **Kind**: alt; read by the worker, no SOURCES panel row
- **Endpoints**: `https://en.wikipedia.org/w/api.php?action=parse&page=List_of_U.S._states_by_credit_rating`
- **Auth**: none — public API
- **Coverage**: S&P, Moody's and Fitch general-obligation ratings of the 50 states + DC, Fitch action dates
- **Delay**: irregular — as editors update the page (basis: docs)
- **Revisions**: community-edited page
- **Automatic fallback**: none — none
- **Manual alternatives**: none
- **Cache**: 1d `sources/us_state_ratings.py:TTL` (ttl)
- **Rate limits**: none documented
- **Storage / export / ASK**: sqlite_cache / allowed / public — CC BY-SA
- **Declared exceptions**: none
- **Declared gaps**: none
- **Routes checked against ai_exposure**: `^/api/muni/ratings$`
- **Fixtures**: none; older tests: test_muni.py; gap: tests/fixtures/bonds/state_ratings.wiki
- **Canary**: none — no canary yet
- **Unverified**: coverage

## Previsões de câmbio de bancos (ING THINK, Scotiabank) (`fxbanks`)

- **Kind**: macro; read by the worker, no SOURCES panel row
- **Endpoints**: `https://think.ing.com/articles/`, `https://www.scotiabank.com/content/dam/scotiabank/sub-brands/scotiabank-economics/english/documents/foreign-exchange-outlook/`
- **Auth**: none — keyless
- **Coverage**: ING FX Talking (G10, EMEA, LatAm, Asia; 1M-12M) and Scotiabank FX Outlook (quarter-ends, year-ends)
- **Delay**: scheduled — monthly publications (basis: docs)
- **Revisions**: each edition replaces the last; vintages kept in kv (fxfc.py)
- **Automatic fallback**: none — a publisher that fails is named in errors
- **Manual alternatives**: none
- **Cache**: 12h `sources/fxbanks.py:TTL` (ttl)
- **Rate limits**: none documented
- **Storage / export / ASK**: sqlite_cache / personal_use / public — publicações abertas dos bancos, com atribuição e link
- **Declared exceptions**: none
- **Declared gaps**: none
- **Routes checked against ai_exposure**: `^/api/fxfc$`, `^/api/fxecr$`
- **Fixtures**: none; older tests: test_fxbanks.py; gap: synthetic issues in fixtures mode, trimmed samples in the test
- **Canary**: none — no canary yet
- **Unverified**: nothing flagged

## BTS, BCB SGS veículos e ACEA (estatísticas do setor) (`industry_stats`)

- **Kind**: macro; read by the worker, no SOURCES panel row
- **Endpoints**: `https://data.bts.gov/resource/crem-w557.json`, `https://api.bcb.gov.br/dados/serie/bcdata.sgs.{code}/dados`, `https://www.acea.auto/files/Press_release_car_registrations_{month}_{year}.pdf`
- **Auth**: none — public files and open APIs
- **Coverage**: US airline and vehicle series (BTS), Brazil vehicle sales, production and exports (ANFAVEA / Fenabrave through SGS) and EU car registrations by country and power source (ACEA press release)
- **Delay**: scheduled — monthly, one to three months after the period (basis: docs)
- **Revisions**: BTS and SGS revise past months; each ACEA release is a new file
- **Automatic fallback**: none — none; a failing source leaves its block with an error
- **Manual alternatives**: none
- **Cache**: 12h `sources/industry.py:TTL` (ttl)
- **Rate limits**: none documented
- **Storage / export / ASK**: sqlite_cache / allowed / public — BTS public domain, BCB open data; ACEA figures quoted with attribution
- **Declared exceptions**: none
- **Declared gaps**: none
- **Routes checked against ai_exposure**: `^/api/indstats/(air|auto|retail)$`
- **Fixtures**: none; older tests: test_indstats.py; gap: samples inside test_indstats.py
- **Canary**: none — no canary yet
- **Unverified**: delay

## USGS, USDA PSD, OWID e LME (oferta de commodities) (`commsupply`)

- **Kind**: macro; read by the worker, no SOURCES panel row
- **Endpoints**: `https://www.sciencebase.gov/catalog/item/696a75d5d4be0228872d3bf8`, `https://ourworldindata.org/grapher/{slug}.csv`, `https://apps.fas.usda.gov/psdonline/downloads`, `https://www.westmetall.com/en/markdaten.php`
- **Auth**: none — public files and pages
- **Coverage**: world mine and smelter production by country (USGS MCS 2026), oil and gas production (OWID), agricultural production and exports (USDA PSD) and LME cash settlements (Westmetall)
- **Delay**: scheduled — USGS yearly, PSD monthly, OWID yearly, LME daily (basis: docs)
- **Revisions**: files are replaced whole on each release
- **Automatic fallback**: none — none; a failing source leaves its table out with an error
- **Manual alternatives**: none
- **Cache**: 7d `sources/commsupply.py:TTL` (ttl)
- **Rate limits**: none documented
- **Storage / export / ASK**: sqlite_and_raw_cache / allowed / public — USGS and USDA public domain; OWID CC BY 4.0; Westmetall public table, quoted with attribution
- **Declared exceptions**: none
- **Declared gaps**: none
- **Routes checked against ai_exposure**: `^/api/commresearch/playbook/([A-Za-z]{3,14})$`
- **Fixtures**: none; older tests: test_commresearch.py; gap: samples inside test_commresearch.py
- **Canary**: none — no canary yet
- **Unverified**: delay

## ESMA European Rating Platform (`esma_ratings`)

- **Kind**: filings; read by the worker, no SOURCES panel row
- **Endpoints**: `https://registers.esma.europa.eu/solr/esma_registers_radar/select`
- **Auth**: none — keyless
- **Coverage**: ratings and rating actions of the agencies registered in the EU, sovereigns and companies, since July 2015
- **Delay**: irregular — published by the agencies to ESMA (basis: docs)
- **Revisions**: replaced
- **Automatic fallback**: none — none
- **Manual alternatives**: none
- **Cache**: 12h `sources/esma_ratings.py:TTL` (ttl)
- **Rate limits**: none documented
- **Storage / export / ASK**: sqlite_cache / allowed / public — public register of an EU authority; cite the source
- **Declared exceptions**: none
- **Declared gaps**: none
- **Routes checked against ai_exposure**: `^/api/ratinghist$`, `^/api/ratingchanges$`, `^/api/ratingtrends$`
- **Fixtures**: none; older tests: test_sovereign_screens.py; gap: inline records in test_sovereign_screens.py
- **Canary**: none — no canary yet
- **Unverified**: nothing flagged

## DTCC SDR, CDS soberanos (`sdr_sovcds`)

- **Kind**: market_data; read by the worker, no SOURCES panel row
- **Endpoints**: none (local)
- **Auth**: none — public bucket, no key (same as the DTCC SDR entry)
- **Coverage**: sovereign single-name CDS trades disseminated in the US (SEC and CFTC daily files)
- **Delay**: eod — the day's file appears after midnight UTC (basis: code)
- **Revisions**: new trades only are read
- **Automatic fallback**: none — none: Damodaran's yearly CDS snapshot is shown as such when nothing traded
- **Manual alternatives**: none
- **Cache**: 30d `sources/sdr_sovcds.py:TTL` (ttl)
- **Rate limits**: none documented
- **Storage / export / ASK**: sqlite_cache / allowed / public — public dissemination required by CFTC part 43 / SEC Regulation SBSR
- **Declared exceptions**: none
- **Declared gaps**: none
- **Routes checked against ai_exposure**: `^/api/sovcds$`, `^/api/sovcds/history$`, `^/api/sovrisk$`
- **Fixtures**: none; older tests: test_sovereign_screens.py; gap: inline CSV in test_sovereign_screens.py
- **Canary**: none — no canary yet
- **Unverified**: nothing flagged

## Bank Negara Malaysia (Open API) (`bnm`)

- **Kind**: macro; read by the worker, no SOURCES panel row
- **Endpoints**: `https://api.bnm.gov.my/public`
- **Auth**: none — keyless open API
- **Coverage**: Islamic interbank rates by tenor and the overnight policy rate
- **Delay**: eod — daily (basis: docs)
- **Revisions**: replaced
- **Automatic fallback**: none — none
- **Manual alternatives**: none
- **Cache**: 6h `sources/bnm.py:TTL` (ttl)
- **Rate limits**: none documented
- **Storage / export / ASK**: sqlite_cache / allowed / public — official open data; cite the source
- **Declared exceptions**: none
- **Declared gaps**: none
- **Routes checked against ai_exposure**: `^/api/islm$`
- **Fixtures**: none; older tests: test_macro_boards.py; gap: inline payloads in test_macro_boards.py
- **Canary**: none — no canary yet
- **Unverified**: nothing flagged

## Fluxos de carteira (MoF Japão, BCE) (`portflows`)

- **Kind**: macro; read by the worker, no SOURCES panel row
- **Endpoints**: `https://www.mof.go.jp/policy/international_policy/reference/itn_transactions_in_securities/week.csv`, `https://data-api.ecb.europa.eu/service/data/BPS`
- **Auth**: none — keyless public files
- **Coverage**: Japan's weekly cross-border securities transactions and the euro area's monthly portfolio investment
- **Delay**: scheduled — Japan about one week; euro area about two months (basis: docs)
- **Revisions**: replaced, past periods revised
- **Automatic fallback**: none — none
- **Manual alternatives**: none
- **Cache**: 12h `sources/portflows.py:TTL` (ttl)
- **Rate limits**: none documented
- **Storage / export / ASK**: sqlite_cache / allowed / public — official statistics; cite the source
- **Declared exceptions**: none
- **Declared gaps**: none
- **Routes checked against ai_exposure**: `^/api/wfii/global$`
- **Fixtures**: none; older tests: test_macro_boards.py; gap: inline CSV in test_macro_boards.py
- **Canary**: none — no canary yet
- **Unverified**: nothing flagged

## Banco da Rússia (pesquisa monetária) (`cbr_survey`)

- **Kind**: macro; read by the worker, no SOURCES panel row
- **Endpoints**: `https://www.cbr.ru/vfs/eng/statistics/credit_statistics/survey/survey_cb_e.xlsx`
- **Auth**: none — public file
- **Coverage**: monthly central bank survey: net foreign assets, claims and monetary base
- **Delay**: scheduled — about six weeks after the month (basis: docs)
- **Revisions**: replaced whole
- **Automatic fallback**: none — none
- **Manual alternatives**: none
- **Cache**: 1d `sources/cbr_survey.py:TTL` (ttl)
- **Rate limits**: none documented
- **Storage / export / ASK**: sqlite_cache / allowed / public — official statistics; cite the source
- **Declared exceptions**: none
- **Declared gaps**: none
- **Routes checked against ai_exposure**: `^/api/cbrt/([A-Za-z]+)$`
- **Fixtures**: none; older tests: test_macro_boards.py; gap: workbook built in test_macro_boards.py
- **Canary**: none — no canary yet
- **Unverified**: nothing flagged

## Dívida municipal EUA (CDIAC DebtWatch, Texas BRB, dados abertos de NY, SEC N-PORT) (`muni_debt`)

- **Kind**: market_data; read by the worker, no SOURCES panel row
- **Endpoints**: `https://debtwatch.treasurer.ca.gov/api/dataset/issues/search`, `https://data.texas.gov/resource/3qmf-seku.json`, `https://data.ny.gov/resource/83xh-6x8i.json`, `https://www.sec.gov/cgi-bin/browse-edgar`
- **Auth**: none — public APIs; the SEC N-PORT part needs the SEC_USER_AGENT of the edgar entry
- **Coverage**: California muni issues, proposed sales and defaults; Texas local debt; New York authority issues with CUSIP; holdings of 4 muni ETFs; California rating changes by agency between successive sales
- **Delay**: irregular — California as issuers report; Texas yearly; New York to fiscal year 2024; N-PORT about two months (basis: docs)
- **Revisions**: issuers amend their reports
- **Automatic fallback**: none — none
- **Manual alternatives**: none
- **Cache**: 6h `sources/muni_debt.py:TTL` (ttl); 7d `sources/muni_debt.py:NPORT_TTL` (ttl); 7d `sources/muni_debt.py:CHANGES_TTL` (ttl)
- **Rate limits**: none documented
- **Storage / export / ASK**: sqlite_and_raw_cache / allowed / public — dados oficiais públicos
- **Declared exceptions**: none
- **Declared gaps**: none
- **Routes checked against ai_exposure**: `^/api/muni/calendar$`, `^/api/muni/search$`, `^/api/muni/actions$`
- **Fixtures**: none; older tests: test_muni.py; gap: fixtures mode and trimmed samples inside test_muni.py
- **Canary**: none — no canary yet
- **Unverified**: nothing flagged

## Incidentes em refinarias (US Coast Guard NRC, EIA Refinery Capacity Report, 8-K no SEC EDGAR) (`refinery_events`)

- **Kind**: alt; read by the worker, no SOURCES panel row
- **Endpoints**: `https://nrc.uscg.mil/FOIAFiles/CY{yy}.xlsx`, `https://www.eia.gov/petroleum/refinerycapacity/`, `https://efts.sec.gov/LATEST/search-index`
- **Auth**: none — public files; the planned-turnaround part needs the SEC_USER_AGENT of the edgar entry
- **Coverage**: releases, fires and upsets reported by telephone at US refineries; capacity of each refinery by unit; planned turnarounds the large refiners announce in 8-K releases
- **Delay**: scheduled — the NRC file is refreshed weekly; the capacity report is yearly (basis: docs)
- **Revisions**: initial reports, later updates arrive as new reports
- **Automatic fallback**: none — none
- **Manual alternatives**: none
- **Cache**: 2d `sources/refinery_events.py:NRC_TTL` (ttl); 30d `sources/refinery_events.py:CAP_TTL` (ttl)
- **Rate limits**: none documented
- **Storage / export / ASK**: sqlite_and_raw_cache / allowed / public — dados do governo dos EUA
- **Declared exceptions**: none
- **Declared gaps**: none
- **Routes checked against ai_exposure**: `^/api/doe/outages$`
- **Fixtures**: none; older tests: test_refinery_events.py; gap: fixtures mode and synthetic workbooks inside test_refinery_events.py
- **Canary**: none — no canary yet
- **Unverified**: nothing flagged

## World Benchmarking Alliance (Social Benchmark) e SBTi (metas de clima) (`wba_sbti`)

- **Kind**: alt; read by the worker, no SOURCES panel row
- **Endpoints**: `https://www.worldbenchmarkingalliance.org/latest/data-set-2024-social-benchmark`, `https://files.sciencebasedtargets.org/production/files/companies-excel.xlsx`
- **Auth**: none — public files
- **Coverage**: social scores of about 2,000 large companies (WBA, 2024) and company climate targets (SBTi)
- **Delay**: irregular — WBA yearly; SBTi file updated weekly (basis: docs)
- **Revisions**: publishers restate
- **Automatic fallback**: none — none
- **Manual alternatives**: none
- **Cache**: 30d `sources/esgratings.py:TTL` (ttl)
- **Rate limits**: none documented; code gaps `WBA` 1.0s, `SBTi` 1.0s
- **Storage / export / ASK**: sqlite_cache / personal_use / public — WBA CC BY 4.0; SBTi só uso pessoal/não comercial, com crédito
- **Declared exceptions**: none
- **Declared gaps**: none
- **Routes checked against ai_exposure**: `^/api/esg/([A-Za-z0-9.\-]+(?: (?:US|BZ))?)/scores$`
- **Fixtures**: none; older tests: test_esg.py; gap: fixtures mode and small workbooks inside test_esg.py
- **Canary**: none — no canary yet
- **Unverified**: nothing flagged

## InfoLink (preços à vista da cadeia solar) (`infolink`)

- **Kind**: market_data; read by the worker, no SOURCES panel row
- **Endpoints**: `https://www.infolink-group.com/spot-price/`
- **Auth**: none — public page
- **Coverage**: weekly spot quotes of polysilicon, wafer, cell and module (visible table only)
- **Delay**: scheduled — weekly (basis: docs)
- **Revisions**: not revised here
- **Automatic fallback**: none — none
- **Manual alternatives**: none
- **Cache**: 12h `sources/pvspot.py:TTL` (ttl)
- **Rate limits**: none documented
- **Storage / export / ASK**: sqlite_cache / personal_use / public — os termos pedem citação; só uso pessoal
- **Declared exceptions**: none
- **Declared gaps**: none
- **Routes checked against ai_exposure**: `^/api/pvmo$`
- **Fixtures**: none; older tests: test_solarpv.py; gap: fixtures mode and a trimmed page inside test_solarpv.py
- **Canary**: none — no canary yet
- **Unverified**: delay

## FMSbonds (lista pública de ofertas de munis) (`muni_offers`)

- **Kind**: market_data; read by the worker, no SOURCES panel row
- **Endpoints**: `https://fmbnd.investor.trading2.fast-trade.com/fmsbonds/bondsearch.do?bondfinder=all&listOfferings.x=true`
- **Auth**: none — public page, no login
- **Coverage**: municipal bonds one dealer offers now: state, ratings, coupon, maturity, price, yields; no CUSIP
- **Delay**: irregular — as the dealer updates its list (basis: docs)
- **Revisions**: offerings are withdrawn when sold
- **Automatic fallback**: none — none
- **Manual alternatives**: none
- **Cache**: 6h `sources/muni_offers.py:TTL` (ttl)
- **Rate limits**: none documented
- **Storage / export / ASK**: sqlite_cache / personal_use / public — conteúdo da corretora, só uso pessoal
- **Declared exceptions**: none
- **Declared gaps**: none
- **Routes checked against ai_exposure**: `^/api/muni/offers$`
- **Fixtures**: none; older tests: test_muni.py; gap: fixtures mode and sample rows inside test_muni.py
- **Canary**: none — no canary yet
- **Unverified**: nothing flagged

## Eurex (estatísticas do dia) (`eurex`)

- **Kind**: market_data; read by the worker, no SOURCES panel row
- **Endpoints**: `https://www.eurex.com/api/v1/overallstatistics/{pid}`
- **Auth**: none — public JSON, no key
- **Coverage**: daily settlement, volume and open interest of the Bund, Bobl, Schatz, Buxl, BTP and OAT futures
- **Delay**: eod — published after the session (basis: code)
- **Revisions**: overwrite; the previous day's settlements are kept for the change
- **Automatic fallback**: none — stale cache is served when a refresh fails
- **Manual alternatives**: none
- **Cache**: 6h `sources/eurex.py:TTL` (ttl)
- **Rate limits**: robots.txt Crawl-delay: 30; code gaps `Eurex` 30.0s
- **Storage / export / ASK**: sqlite_cache / personal_use / public — termos do site: uso pessoal e não comercial
- **Declared exceptions**: none
- **Declared gaps**: none
- **Routes checked against ai_exposure**: `^/api/ratefut$`, `^/api/ratefut/hedge$`
- **Fixtures**: none; older tests: test_ratefut.py; gap: fixtures mode and trimmed samples inside test_ratefut.py
- **Canary**: none — no canary yet
- **Unverified**: nothing flagged

## Calendários de emissões municipais (Ehlers, Fiscal Advisors, Filadélfia) (`muni_calendars`)

- **Kind**: calendar; read by the worker, no SOURCES panel row
- **Endpoints**: `https://www.ehlers-inc.com/bond-sales/`, `https://www.fiscaladvisors.com/bond-and-note-sales/`, `https://www.phila.gov/programs/investor-information/bond-calendar/`
- **Auth**: none — public pages, no key
- **Coverage**: upcoming competitive sales of two municipal advisors' clients and the City of Philadelphia's planned sales
- **Delay**: irregular — as each publisher updates its page (basis: code)
- **Revisions**: overwrite
- **Automatic fallback**: none — none
- **Manual alternatives**: none
- **Cache**: 6h `sources/muni_calendars.py:TTL` (ttl)
- **Rate limits**: Ehlers robots.txt Crawl-delay: 10; code gaps `Ehlers` 10.0s
- **Storage / export / ASK**: sqlite_cache / personal_use / public — páginas de terceiros: uso pessoal, com link
- **Declared exceptions**: none
- **Declared gaps**: none
- **Routes checked against ai_exposure**: `^/api/muni/calendar$`
- **Fixtures**: none; older tests: test_muni.py; gap: fixtures mode and trimmed samples inside test_muni.py
- **Canary**: none — no canary yet
- **Unverified**: nothing flagged

## B3 Fundos.NET (documentos de FIIs) (`fnet`)

- **Kind**: filings; read by the worker, no SOURCES panel row
- **Endpoints**: `https://fnet.bmfbovespa.com.br/fnet/publico/`
- **Auth**: none — public endpoints the fnet web page itself calls; no key
- **Coverage**: documents a listed fund files, by CNPJ: management reports, material facts, notices, structured informes
- **Delay**: irregular — as the administrator files them (unverified) (basis: unverified)
- **Revisions**: a replaced or cancelled document changes status and is left out of the list (unverified)
- **Automatic fallback**: none — a failed refresh keeps the last listing, marked stale
- **Manual alternatives**: none
- **Cache**: 6h `fiidocs.py:LIST_TTL` (ttl); 7d `fiidocs.py:ID_TTL` (ttl)
- **Rate limits**: none documented
- **Storage / export / ASK**: sqlite_cache / allowed / public — public regulatory filings
- **Declared exceptions**: none
- **Declared gaps**: none
- **Routes checked against ai_exposure**: `^/api/fiidocs/([A-Za-z0-9]{5,7})$`
- **Fixtures**: none; older tests: test_fiidocs.py; gap: listing parser and provider shape covered by test_fiidocs.py, no 4-case fixture yet
- **Canary**: none — no canary yet
- **Unverified**: delay, revision

## Banco Central SGS (`bcb`)

- **Kind**: macro; SOURCES panel connector
- **Endpoints**: `https://api.bcb.gov.br/dados/serie/bcdata.sgs.{code}/dados`, `https://www3.bcb.gov.br/sgspub/`
- **Auth**: none — open data, no credential
- **Coverage**: ~35 curated SGS series (Selic, IPCA, IGP, PTAX, reserves, credit, debt…) plus any series code a user types
- **Delay**: scheduled — daily series after the business day, monthly ones when the institute releases; per series (not measured) (basis: unverified)
- **Revisions**: refetch of the last 100 days on expiry catches late prints; rows are INSERT OR REPLACE by (series, date) (code)
- **Automatic fallback**: none — stale: the cached window is served with stale=True and the error text when a refresh fails
- **Manual alternatives**: none
- **Cache**: 6h `sources/bcb.py:TTL` (ttl); SGS limits daily series to 10-year windows per request (chunked)
- **Rate limits**: none documented
- **Storage / export / ASK**: sqlite_cache / allowed / public — dados abertos
- **Declared exceptions**: none
- **Declared gaps**: none
- **Routes checked against ai_exposure**: `^/api/macro/([A-Za-z]+)$`, `^/api/series/([A-Za-z0-9:%_.\-]+)$`
- **Fixtures**: `bcb` (success, empty, revision, error)
- **Canary**: `bcb_sgs`
- **Unverified**: delay

## Notícias Brasil (`news`)

- **Kind**: news; SOURCES panel connector
- **Endpoints**: `https://servicodados.ibge.gov.br/api/v3/noticias/`, `https://www.bcb.gov.br/api/feed/sitebcb/sitefeeds/noticias`, `https://www.gov.br/cvm/pt-br/`, `https://g1.globo.com/rss/g1/economia/`, `https://www.infomoney.com.br/feed/`
- **Auth**: none — public RSS / JSON feeds
- **Coverage**: IBGE, BCB (news, press notes, Copom), CVM plus 11 outlets; title, link and a lead of at most 300 characters
- **Delay**: realtime — as the outlet publishes; polled, not pushed (interval not re-verified) (basis: unverified)
- **Revisions**: items are keyed by link; an edited title is not re-ingested (unverified)
- **Automatic fallback**: none — a feed that fails is listed in the poll notes; the others keep working
- **Manual alternatives**: none
- **Cache**: none declared; items kept RETENTION_DAYS=60 (newsfeed.py); polling cadence unverified
- **Rate limits**: none documented
- **Storage / export / ASK**: sqlite_cache / personal_use / personal — title, link and lead only; personal use (connectors licence)
- **Declared exceptions**: none
- **Declared gaps**: none
- **Routes checked against ai_exposure**: `^/api/news$`
- **Fixtures**: none; older tests: test_newsfeed.py; gap: 11 RSS dialects; parsing covered by test_newsfeed.py, no 4-case fixture yet
- **Canary**: `news_rss`
- **Unverified**: delay, revision, cache

## brapi (`brapi`)

- **Kind**: market_data; SOURCES panel connector
- **Endpoints**: `https://brapi.dev/api/quote/`, `https://brapi.dev/api`, `https://icons.brapi.dev/icons/`, `https://brapi.dev/api/v2/options/`, `https://brapi.dev/api/v2/futures/`, `https://brapi.dev/api/v2/futures/options/`
- **Auth**: key_optional — BRAPI_TOKEN as the `token` query parameter only (no Bearer header); without it only 4 public test tickers and ~3 months of history
- **Coverage**: B3 quotes, daily history, dividends and share events; v2 news, earnings calendar and stock screener; Pro: fundamentals, FIIs, funds, futures, options, Tesouro, CVM insiders
- **Delay**: delayed — quote latency not measured here; futures/options/FII data are end of day, refreshed by brapi once a night (code comments of brapi_futures / brapi_options) (basis: unverified)
- **Revisions**: dividend and share-event lists are replaced on each refetch (cache version v4); restated bars follow brapi's events
- **Automatic fallback**: `fred` (preços WTI/BRENT) — WTI/BRENT only: FRED's public CSV (macroseries.py; not the keyed FRED API); quotes of other tickers have no substitute; a cached answer is served stale after a failed refresh (brapi.py stale_error); longer history: see the manual alternatives
- **Manual alternatives**: `b3`
- **Cache**: 15min `sources/brapi.py:TTL` (ttl); 6h `sources/brapi.py:LONG_TTL` (ttl); 12h `sources/brapi_pro.py:TTL` (ttl); 6h `sources/brapi_pro.py:LIST_TTL` (ttl); 12h `sources/brapi_fii.py:TTL` (ttl); 1h `sources/brapi_options.py:CHAIN_TTL` (ttl); 6h `sources/brapi_futures.py:TTL` (ttl); 3h `sources/brapi_tesouro.py:TTL` (ttl); 1d `sources/brapi_insiders.py:TTL` (ttl); 30d `logos.py:TTL` (ttl); 6h `logos.py:MISS_TTL` (negative cache); raw payloads are cached per request in the raw file cache as well; company logos (logos.py, GET /api/logo/<ticker>, UI only) are fetched from the icon URL in the cached quote / asset-list payloads and kept in the raw cache (brapi_logos)
- **Rate limits**: monthly request quota counted per process (net.QUOTA_LIMITS['brapi'], PERSONALBB_BRAPI_QUOTA, default 500000); Pro: up to 20 tickers per request; sandbox options host 20 requests/min (0.05 s / 3.1 s gaps below); code gaps `brapi Pro (opções, histórico)` 0.05s, `brapi sandbox (opções)` 3.1s
- **Storage / export / ASK**: sqlite_and_raw_cache / allowed / public — brapi terms; Pro fields need the user's own plan
- **Declared exceptions**: none
- **Declared gaps**: none
- **Routes checked against ai_exposure**: `^/api/quotes$`, `^/api/prices/([A-Za-z0-9._^=\-]+)$`
- **Fixtures**: none; older tests: test_brapi_options_hist.py, test_comps_brapi_pro.py, test_market_sources.py; gap: quote/history parsing is interleaved with the cache; covered by the existing tests, no 4-case fixture yet
- **Canary**: `brapi`
- **Unverified**: delay

## B3 COTAHIST (manual) (`b3`)

- **Kind**: market_data; SOURCES panel connector
- **Endpoints**: `https://www.b3.com.br/pt_br/market-data-e-indices/servicos-de-dados/market-data/historico/mercado-a-vista/cotacoes-historicas/`
- **Auth**: none — the user downloads the file by hand; the app never fetches it (B3 forbids automatic collection)
- **Coverage**: Full daily history of B3 cash-market instruments from COTAHIST_AAAA.ZIP / COTAHIST_DDDMMAAAA.ZIP
- **Delay**: eod — file published after the close; imported when the user drops it into IMPORT (basis: docs)
- **Revisions**: a re-import replaces rows by (ticker, date); bars are restated to today's shares with brapi share events (docs/contracts.md)
- **Automatic fallback**: none — no automatic fallback: the import is the data; brapi bars cover the last sessions and its events restate the raw bars
- **Manual alternatives**: `brapi`
- **Cache**: none declared; no cache: the import is the data
- **Rate limits**: none: nothing is requested
- **Storage / export / ASK**: user_import / allowed / public — B3 data may not be collected automatically: manual import only
- **Declared exceptions**: none
- **Declared gaps**: none
- **Routes checked against ai_exposure**: `^/api/prices/([A-Za-z0-9._^=\-]+)$`
- **Fixtures**: none; older tests: test_cotahist_screen.py; gap: fixed-width 245-byte records; covered by test_cotahist_screen.py
- **Canary**: none — manual source, never fetched by the app; a canary would be an automatic collection
- **Unverified**: nothing flagged

## B3 Boletim Diário (`b3bdi`)

- **Kind**: market_data; SOURCES panel connector
- **Endpoints**: `https://arquivos.b3.com.br/bdi`
- **Auth**: none — public JSON tables, no login
- **Coverage**: Securities lending (SI), instrument registry, fixed income (DEB/RELS), flow and liquidity tables
- **Delay**: eod — GET /bdi/table/workday gives the last session with published tables (basis: code)
- **Revisions**: a past date's table is immutable once published (PAST_TTL 30 days); the current one is refreshed every 6 h
- **Automatic fallback**: none — none
- **Manual alternatives**: none
- **Cache**: 6h `sources/b3_bdi.py:RECENT_TTL` (ttl); 30d `sources/b3_bdi.py:PAST_TTL` (ttl)
- **Rate limits**: take above ~1000 rows answers HTTP 400 (module docstring)
- **Storage / export / ASK**: sqlite_and_raw_cache / personal_use / public — dados públicos B3; uso pessoal
- **Declared exceptions**: none
- **Declared gaps**: none
- **Routes checked against ai_exposure**: `^/api/si$`, `^/api/deb$`
- **Fixtures**: none; older tests: test_lending.py, test_debentures.py; gap: table JSON covered by test_lending.py / test_debentures.py
- **Canary**: `b3_bdi`
- **Unverified**: nothing flagged

## ANBIMA debêntures (`anbima`)

- **Kind**: market_data; SOURCES panel connector
- **Endpoints**: `https://www.anbima.com.br/pt_br/informar/taxas-de-debentures.htm`, `https://www.anbima.com.br/informacoes/vna/vna.asp`
- **Auth**: none — public pages / files
- **Coverage**: Indicative rates and PU of debentures, last 5 business days, history kept locally; VNA of federal bonds
- **Delay**: eod — daily indicative values published after the close (not measured) (basis: unverified)
- **Revisions**: history is kept locally; a restated indicative value for a past day is not re-fetched (unverified)
- **Automatic fallback**: none — none
- **Manual alternatives**: none
- **Cache**: 6h `tesouro.py:ANBIMA_TTL` (ttl)
- **Rate limits**: none documented
- **Storage / export / ASK**: sqlite_cache / personal_use / public — dados públicos ANBIMA
- **Declared exceptions**: none
- **Declared gaps**: none
- **Routes checked against ai_exposure**: `^/api/deb$`, `^/api/vna$`
- **Fixtures**: none; older tests: test_debentures.py, test_tesouro.py; gap: covered by the existing tests
- **Canary**: `anbima`
- **Unverified**: delay, revision

## debentures.com.br (SND) (`snd`)

- **Kind**: market_data; SOURCES panel connector
- **Endpoints**: `https://www.debentures.com.br/`
- **Auth**: none — public site
- **Coverage**: Characteristics of debenture issues
- **Delay**: irregular — as issues are registered; 24 h cache (basis: unverified)
- **Revisions**: issue characteristics may be amended; refetched when the 24 h cache expires
- **Automatic fallback**: none — none
- **Manual alternatives**: none
- **Cache**: 1d `debentures.py:SND_TTL` (ttl)
- **Rate limits**: none documented
- **Storage / export / ASK**: sqlite_cache / personal_use / public — dados públicos SND
- **Declared exceptions**: none
- **Declared gaps**: none
- **Routes checked against ai_exposure**: `^/api/deb/([A-Za-z0-9]+)$`
- **Fixtures**: none; older tests: test_debentures.py; gap: covered by test_debentures.py
- **Canary**: `snd`
- **Unverified**: delay

## FRED (St. Louis Fed) (`fred`)

- **Kind**: macro; SOURCES panel connector
- **Endpoints**: `https://api.stlouisfed.org/fred/series/observations`
- **Auth**: key_required — FRED_API_KEY as an api_key query parameter (never logged: net redacts it)
- **Coverage**: US macro and rates; curated 8 series in the MACRO US panel plus any FRED series id; ALFRED vintages in VINT
- **Delay**: scheduled — per series: daily rates next business day, monthly series at the agency's release (basis: docs)
- **Revisions**: rows are INSERT OR REPLACE by (series, date), so a revised value overwrites; real-time vintages via VINT / ALFRED
- **Automatic fallback**: none — none: only the stale cache of the same source
- **Manual alternatives**: none
- **Cache**: 6h `sources/fred.py:TTL` (ttl)
- **Rate limits**: 120 requests/minute per key (FRED docs, vintages.py comment); code gaps `ALFRED` 0.5s
- **Storage / export / ASK**: sqlite_cache / allowed / public — termos FRED; some series carry third-party copyright (unverified per series)
- **Declared exceptions**: none
- **Declared gaps**: none
- **Routes checked against ai_exposure**: `^/api/series/([A-Za-z0-9:%_.\-]+)$`, `^/api/vint$`
- **Fixtures**: `fred` (success, empty, revision, error)
- **Canary**: `fred`
- **Unverified**: coverage, policy

## SEC EDGAR (`edgar`)

- **Kind**: filings; SOURCES panel connector
- **Endpoints**: `https://data.sec.gov/api/xbrl/companyfacts/CIK{cik 010d}.json`, `https://data.sec.gov/submissions/CIK{cik 010d}.json`, `https://data.sec.gov/api/xbrl/frames`, `https://www.sec.gov/files/company_tickers.json`, `https://www.sec.gov/Archives/edgar/data/`, `https://efts.sec.gov/LATEST/search-index`, `https://www.sec.gov/search-filings/standard-industrial-classification-sic-code-list`
- **Auth**: key_required — SEC_USER_AGENT (name + e-mail) as the User-Agent header, as the SEC requires
- **Coverage**: US tickers, profiles, 10-K/10-Q XBRL company facts and frames (one concept across filers), filings index, Form 4 insiders, 13F data sets, fails-to-deliver, 8-K item 2.02 earnings releases (EX-99.1 operating KPIs for ALTD, sources/kpi8k.py)
- **Delay**: scheduled — XBRL facts appear after the filing is accepted; companyfacts is cached for a day here (basis: docs)
- **Revisions**: companyfacts keeps every filing of a period: the latest filed value wins and restated=True when values differ (code)
- **Automatic fallback**: none — none: SEC is the only filings source; stale file cache is served when a refresh fails
- **Manual alternatives**: none
- **Cache**: 3650d `sources/edgar_form4.py:DOC_TTL` (ttl); 30d `sources/edgar_form4.py:PAGE_TTL` (ttl); 1d `sources/edgar_frames.py:SHORT_TTL` (ttl); 30d `sources/edgar_frames.py:LONG_TTL` (ttl); 1d `sources/edgar.py:DAY` (ttl (companyfacts 1 DAY, tickers 7 DAY, inline)); 1h `sources/edgar_fts.py:TTL` (ttl); 7d `sources/edgar_fts.py:CLOSED_TTL` (ttl); 30d `sources/edgar_fts.py:SIC_TTL` (ttl); 3650d `sources/kpi8k.py:INDEX_TTL` (ttl (8-K filing index pages; the EX-99.1 exhibit is read transiently, never kept))
- **Rate limits**: 10 requests/second (SEC fair access); code gaps `SEC EDGAR` 0.11s
- **Storage / export / ASK**: raw_file_cache / allowed / public — domínio público
- **Declared exceptions**: none
- **Declared gaps**: none
- **Routes checked against ai_exposure**: `^/api/fin/([A-Za-z0-9._^=\-]+)$`
- **Fixtures**: `edgar` (success, empty, revision, error)
- **Canary**: `sec`
- **Unverified**: nothing flagged

## Tiingo (`tiingo`)

- **Kind**: market_data; SOURCES panel connector
- **Endpoints**: `https://api.tiingo.com`
- **Auth**: key_required — TIINGO_API_KEY as a Token header
- **Coverage**: US daily prices (adjusted and raw), dividends and splits; IEX intraday
- **Delay**: eod — end-of-day bars; the IEX feed is intraday (not measured) (basis: docs)
- **Revisions**: adj_close is restated by Tiingo on every corporate action; the refetch overwrites by (ticker, date)
- **Automatic fallback**: `polygon` (barras diárias US); `yahoo` (barras diárias US) — when Tiingo has no key or fails: Polygon (if keyed), then Yahoo; a 6 h stamp avoids retrying (markets._us_fallback)
- **Manual alternatives**: none
- **Cache**: 6h `sources/tiingo.py:TTL` (ttl); 6h `sources/tiingo.py:IEX_HIST_TTL` (ttl); 6h `markets.py:US_FALLBACK_TTL` (ttl)
- **Rate limits**: free plan: 50 symbols/hour and 1000 requests/day (Tiingo docs, not re-checked); code gaps `Tiingo` 0.2s
- **Storage / export / ASK**: sqlite_cache / personal_use / public — uso pessoal (plano gratuito)
- **Declared exceptions**: none
- **Declared gaps**: none
- **Routes checked against ai_exposure**: `^/api/prices/([A-Za-z0-9._^=\-]+)$`
- **Fixtures**: none; older tests: test_market_sources.py; gap: keyed source; refresh() writes sqlite directly (covered by test_market_sources.py)
- **Canary**: none — keyed: the canary has no Tiingo secret
- **Unverified**: rate

## Finnhub (`finnhub`)

- **Kind**: market_data; SOURCES panel connector
- **Endpoints**: `https://finnhub.io/api/v1`
- **Auth**: key_required — FINNHUB_API_KEY as a token parameter
- **Coverage**: US live quote, profile, metrics, analyst recommendations, company and market news
- **Delay**: realtime — free plan quotes are real time for US stocks (Finnhub docs); not re-checked (basis: docs)
- **Revisions**: none stored: live quote and consensus are re-read
- **Automatic fallback**: none — none
- **Manual alternatives**: none
- **Cache**: none declared; short per-call caches inside finnhub.py (not constants)
- **Rate limits**: free plan 60 calls/minute (Finnhub docs, not re-checked); code gaps `Finnhub` 0.25s
- **Storage / export / ASK**: sqlite_cache / personal_use / personal — termos Finnhub (plano gratuito: uso pessoal)
- **Declared exceptions**: none
- **Declared gaps**: none
- **Routes checked against ai_exposure**: `^/api/ern$`
- **Fixtures**: none; gap: keyed source; no pure parse function
- **Canary**: none — keyed: the canary has no Finnhub secret
- **Unverified**: rate, cache, delay

## Alpaca Market Data (`alpaca`)

- **Kind**: market_data; SOURCES panel connector
- **Endpoints**: `https://data.alpaca.markets/v2/stocks/{symbol}/quotes/latest`
- **Auth**: key_required — ALPACA_API_KEY_ID + ALPACA_API_SECRET_KEY in the APCA-API-KEY-ID / APCA-API-SECRET-KEY headers
- **Coverage**: latest bid / ask of US stocks for the security header; free plan = IEX feed only (IEX top of book, not the consolidated NBBO)
- **Delay**: realtime — IEX quotes in real time on the free Basic plan (Alpaca docs); not re-checked (basis: docs)
- **Revisions**: none stored: each quote is re-read
- **Automatic fallback**: none — none: without a key the header shows bid / ask as not given, with a note
- **Manual alternatives**: none
- **Cache**: 15s `bidask.py:MEMO_S` (ttl (memory)); in-memory memo per security (bidask.py)
- **Rate limits**: free plan 200 calls/minute (Alpaca docs, not re-checked)
- **Storage / export / ASK**: memory_only / personal_use / public — termos Alpaca Market Data (plano gratuito: uso pessoal)
- **Declared exceptions**: none
- **Declared gaps**: none
- **Routes checked against ai_exposure**: `^/api/bidask/([A-Za-z0-9._\-=^]{1,40})$`
- **Fixtures**: none; older tests: test_bidask.py; gap: answer shape copied from the Alpaca docs inside test_bidask.py
- **Canary**: none — keyed: the canary has no Alpaca secret
- **Unverified**: rate, delay

## Polygon.io (Massive) (`polygon`)

- **Kind**: market_data; SOURCES panel connector
- **Endpoints**: `https://api.massive.com`, `https://api.polygon.io`
- **Auth**: key_required — POLYGON_API_KEY as a Bearer header
- **Coverage**: US daily raw bars, dividends and splits (free plan: ~2 years of history, end of day)
- **Delay**: eod — end-of-day on the free plan (basis: code)
- **Revisions**: raw (as-traded) bars only; splits and dividends come as events
- **Automatic fallback**: `yahoo` (barras diárias US) — in the US bars route Yahoo is tried when Polygon has no key, fails or returns no bars
- **Manual alternatives**: none
- **Cache**: 6h `sources/polygon.py:DAILY_TTL` (ttl); 1d `sources/polygon.py:REF_TTL` (ttl)
- **Rate limits**: free plan 5 requests/minute
- **Storage / export / ASK**: sqlite_cache / personal_use / public — termos Massive/Polygon (plano gratuito)
- **Declared exceptions**: none
- **Declared gaps**: none
- **Routes checked against ai_exposure**: `^/api/prices/([A-Za-z0-9._^=\-]+)$`
- **Fixtures**: `polygon` (success, empty, revision, error)
- **Canary**: none — keyed: the canary has no Polygon secret
- **Unverified**: nothing flagged

## Yahoo Finance (não oficial) (`yahoo`)

- **Kind**: market_data; SOURCES panel connector
- **Endpoints**: `https://query1.finance.yahoo.com`, `https://query2.finance.yahoo.com`, `https://fc.yahoo.com`
- **Auth**: none — unofficial endpoints, browser-like headers; no key. quoteSummary (EEG) needs an anonymous session: the A3 cookie from fc.yahoo.com and a crumb, memory only
- **Coverage**: Daily prices of any exchange (<symbol>.YF), dividends and splits, intraday, symbol search; US fallback; analyst consensus (EPS trend 0/7/30/60/90 days, revenue, last 4 quarters actual vs estimate) for EEG
- **Delay**: delayed — exchange-dependent (typically 15 min on free quotes); not measured (basis: unverified)
- **Revisions**: a repeated date keeps the last row; adj_close shifts after each dividend (parse_chart); the refetch overwrites
- **Automatic fallback**: none — Yahoo is the last-resort fallback for US ids; nothing behind it
- **Manual alternatives**: none
- **Cache**: 6h `sources/yahoo.py:HIST_TTL` (ttl); 15min `sources/yahoo.py:RECENT_TTL` (ttl); 1d `sources/yahoo.py:SEARCH_TTL` (ttl); 6h `sources/yahoo.py:SUMMARY_TTL` (ttl); 1h `sources/yahoo.py:CRUMB_TTL` (ttl)
- **Rate limits**: none documented (unofficial); 0.3 s gap in code; code gaps `Yahoo Finance` 0.3s
- **Storage / export / ASK**: sqlite_cache / personal_use / public — API não oficial; termos do Yahoo restringem uso automatizado; só uso pessoal
- **Declared exceptions**: none
- **Declared gaps**: none
- **Routes checked against ai_exposure**: `^/api/prices/([A-Za-z0-9._^=\-]+)$`, `^/api/perps$`, `^/api/eeg/([A-Za-z0-9.\-]+)$`, `^/api/ratefut$`, `^/api/swpc/vol$`
- **Fixtures**: `yahoo` (success, empty, revision, error)
- **Canary**: `yahoo_qs`
- **Unverified**: delay

## Cboe índices de volatilidade (`cboe`)

- **Kind**: market_data; SOURCES panel connector
- **Endpoints**: `https://cdn.cboe.com/api/global/delayed_quotes/options/{sym}.json`, `https://cdn.cboe.com/data/us/futures/market_statistics/historical_data/VX/VX_{exp}.csv`
- **Auth**: none — public CDN files
- **Coverage**: US delayed option chains, VIX-family history, VX futures history
- **Delay**: delayed — chains are delayed quotes (Cboe's own label) (basis: code)
- **Revisions**: a settled VX contract file is immutable (VX_DONE_TTL 1 year)
- **Automatic fallback**: none — none
- **Manual alternatives**: none
- **Cache**: 15min `sources/cboe.py:CHAIN_TTL` (ttl); 3h `sources/cboe.py:VX_LIVE_TTL` (ttl); 365d `sources/cboe.py:VX_DONE_TTL` (ttl)
- **Rate limits**: none documented
- **Storage / export / ASK**: sqlite_and_raw_cache / personal_use / public — dados públicos Cboe; uso pessoal
- **Declared exceptions**: none
- **Declared gaps**: none
- **Routes checked against ai_exposure**: `^/api/vxc$`
- **Fixtures**: none; older tests: test_optionsus.py; gap: covered by test_optionsus.py
- **Canary**: `cboe`
- **Unverified**: nothing flagged

## FINRA Reg SHO (`finra_regsho`)

- **Kind**: market_data; read by the worker, no SOURCES panel row
- **Endpoints**: `https://cdn.finra.org/equity/regsho/daily/{venue}shvol{day}.txt`
- **Auth**: none — public daily volumes, no key
- **Coverage**: NMS consolidated FINRA-reported off-exchange volume, individual FINRA facilities and OTC equity
- **Delay**: eod — FINRA daily files after regular trading hours (basis: docs)
- **Revisions**: Day files are refreshed when the cache expires
- **Automatic fallback**: none — none
- **Manual alternatives**: none
- **Cache**: 7d `sources/finra_volume.py:TTL` (ttl)
- **Rate limits**: none documented
- **Storage / export / ASK**: raw_file_cache / personal_use / public — FINRA public data, personal use
- **Declared exceptions**: none
- **Declared gaps**: none
- **Routes checked against ai_exposure**: `^/api/si/([A-Za-z0-9.\-]+)/volume$`
- **Fixtures**: none; older tests: test_posfactor.py; gap: covered by test_posfactor.py
- **Canary**: none — no scheduled canary
- **Unverified**: nothing flagged

## SEC Form N-PORT (`edgar_nport`)

- **Kind**: filings; read by the worker, no SOURCES panel row
- **Endpoints**: `https://www.sec.gov/data-research/sec-markets-data/form-n-port-data-sets`, `https://www.sec.gov/files/dera/data/form-n-port-data-sets/`
- **Auth**: key_required — SEC_USER_AGENT identifying the requester, shared with EDGAR
- **Coverage**: Publicly disseminated holdings filed by US registered funds and ETFs
- **Delay**: scheduled — quarterly bulk release; dates are from each filing (basis: docs)
- **Revisions**: Latest public snapshot by fund series within the release; amendments supersede originals
- **Automatic fallback**: none — Ticker lookup uses the SEC Fails-to-Deliver mapping when holdings omit the ticker
- **Manual alternatives**: none
- **Cache**: 12h `sources/edgarnport.py:TTL` (release index)
- **Rate limits**: 10 requests/second (SEC fair access); code gaps `SEC EDGAR` 0.11s
- **Storage / export / ASK**: raw_file_cache / allowed / public — SEC public filings cached by release with a DuckDB index
- **Declared exceptions**: none
- **Declared gaps**: none
- **Routes checked against ai_exposure**: `^/api/fhldu$`
- **Fixtures**: none; older tests: test_posfactor.py; gap: covered by test_posfactor.py
- **Canary**: none — no scheduled canary
- **Unverified**: nothing flagged

## Kenneth R. French Data Library (`fama_french`)

- **Kind**: market_data; read by the worker, no SOURCES panel row
- **Endpoints**: `https://mba.tuck.dartmouth.edu/pages/faculty/ken.french/ftp/`
- **Auth**: none — public research files, no key
- **Coverage**: US daily and monthly 3F, 5F and momentum; developed daily and emerging monthly factors
- **Delay**: scheduled — current research returns released monthly; daily observations in separate files (basis: docs)
- **Revisions**: Current research series can incorporate revised underlying return data
- **Automatic fallback**: none — none
- **Manual alternatives**: none
- **Cache**: 1d `sources/fama_french.py:TTL` (ttl)
- **Rate limits**: none documented
- **Storage / export / ASK**: raw_file_cache / personal_use / public — local research with source attribution
- **Declared exceptions**: none
- **Declared gaps**: none
- **Routes checked against ai_exposure**: `^/api/fama-french$`
- **Fixtures**: none; older tests: test_posfactor.py; gap: covered by test_posfactor.py
- **Canary**: none — no scheduled canary
- **Unverified**: nothing flagged

## FINRA short interest and OTC (ATS) transparency (`finra`)

- **Kind**: market_data; SOURCES panel connector
- **Endpoints**: `https://api.finra.org/data/group/otcMarket/name/consolidatedShortInterest`, `https://api.finra.org/data/group/otcMarket/name/weeklySummary`
- **Auth**: none — public data API, no key
- **Coverage**: Semi-monthly consolidated short interest of US equities; weekly ATS (per venue) and non-ATS OTC volume per US stock
- **Delay**: scheduled — short interest published twice a month for the settlement date (FINRA calendar); OTC transparency weekly, NMS Tier 1 about 2 weeks and Tier 2 about 4 weeks after the week (basis: docs)
- **Revisions**: FINRA may restate a settlement date or a week; refetched when the cache expires
- **Automatic fallback**: none — none
- **Manual alternatives**: none
- **Cache**: 12h `sources/finra.py:TTL` (ttl); 12h `sources/finra_ats.py:TTL` (ttl)
- **Rate limits**: none documented
- **Storage / export / ASK**: sqlite_cache / personal_use / public — termos FINRA (dados públicos)
- **Declared exceptions**: none
- **Declared gaps**: none
- **Routes checked against ai_exposure**: `^/api/si/([A-Za-z0-9.\-]+)$`, `^/api/ats/([A-Za-z0-9.\-]+)$`
- **Fixtures**: none; older tests: test_lending.py, test_finra_ats.py; gap: covered by test_lending.py and test_finra_ats.py
- **Canary**: `finra`
- **Unverified**: delay, revision

## FINRA TRACE monthly volume and Query API (`finra_trace_api`)

- **Kind**: market_data; SOURCES panel connector
- **Endpoints**: `https://cdn.finra.org/trace/volume/monthly/`, `https://api.finra.org/data/group/fixedIncomeMarket/name/`, `https://ews.fip.finra.org/fip/rest/ews/oauth2/access_token`
- **Auth**: key_required — monthly XLSX keyless; Query API requires FINRA credentials and terms (authenticated calls not live-tested)
- **Coverage**: monthly corporate, agency and securitized volume; authenticated daily corporate, agency and 144A breadth and Treasury volume
- **Delay**: scheduled — monthly report on the third business day; breadth after close; Treasury aggregate next day (basis: docs)
- **Revisions**: FINRA may correct published numbers
- **Automatic fallback**: none — FINRA website links for most active corporate bonds and CUSIP lookup
- **Manual alternatives**: none
- **Cache**: 12h `sources/finra_trace.py:TTL` (ttl)
- **Rate limits**: none documented
- **Storage / export / ASK**: sqlite_and_raw_cache / personal_use / never — FINRA Data, personal non-commercial use only; no redistribution. Query API data displayed on demand.
- **Declared exceptions**: none
- **Declared gaps**: none
- **Routes checked against ai_exposure**: `^/api/trace$`
- **Fixtures**: none; older tests: test_ratescredit.py; gap: XLSX cell layout and Query API examples
- **Canary**: none — no automated canary
- **Unverified**: coverage

## BCB IF.data (`bcb_ifdata`)

- **Kind**: filings; read by the worker, no SOURCES panel row
- **Endpoints**: `https://olinda.bcb.gov.br/olinda/servico/IFDATA`, `https://www3.bcb.gov.br/ifdata/rest/`
- **Auth**: none — public IF.data portal JSON; Olinda directory online, value functions returned HTTP 500
- **Coverage**: nine listed Brazilian bank groups since 2023 Q3, prudential statements and capital, SCR ratings and instrument portfolios
- **Delay**: scheduled — quarterly following publication by BCB (basis: docs)
- **Revisions**: BCB updates the last four quarters with December releases and may revise reports
- **Automatic fallback**: none — official portal JSON is the primary runtime path
- **Manual alternatives**: none
- **Cache**: 1d `sources/ifdata.py:TTL` (ttl); 7d `sources/ifdata.py:QUARTER_TTL` (ttl)
- **Rate limits**: none documented
- **Storage / export / ASK**: sqlite_cache / allowed / public — public BCB IF.data; cite source and period
- **Declared exceptions**: none
- **Declared gaps**: none
- **Routes checked against ai_exposure**: `^/api/banks$`
- **Fixtures**: none; older tests: test_ratescredit.py; gap: portal report IDs and storage format verified live
- **Canary**: none — no automated canary
- **Unverified**: nothing flagged

## BLS (Bureau of Labor Statistics) (`bls`)

- **Kind**: macro; SOURCES panel connector
- **Endpoints**: `https://api.bls.gov/publicAPI/v2/timeseries/data/`
- **Auth**: key_optional — BLS_API_KEY in the POST body (registrationkey); without it 25 queries/day, 10 years per query
- **Coverage**: CPI/PPI, payrolls, unemployment, JOLTS, wages, productivity (SERIES BLS:<id>)
- **Delay**: scheduled — at the BLS release calendar; monthly (basis: docs)
- **Revisions**: BLS sends the latest revised value for each period; annual averages (M13/Q05/S03) are dropped when sub-annual values exist
- **Automatic fallback**: none — no automatic fallback; FRED mirrors many BLS series (manual choice)
- **Manual alternatives**: `fred`
- **Cache**: 12h `sources/bls.py:TTL_DEFAULT` (ttl); 7d `sources/bls.py:TTL`[A] (ttl)
- **Rate limits**: without key 25 queries/day; with key 500/day (module docstring)
- **Storage / export / ASK**: sqlite_cache / allowed / public — domínio público (governo dos EUA)
- **Declared exceptions**: none
- **Declared gaps**: none
- **Routes checked against ai_exposure**: `^/api/series/([A-Za-z0-9:%_.\-]+)$`
- **Fixtures**: `bls` (success, empty, revision, error)
- **Canary**: none — shares a 25/day anonymous quota: a nightly call would eat the user's budget
- **Unverified**: nothing flagged

## BEA (Bureau of Economic Analysis) (`bea`)

- **Kind**: macro; SOURCES panel connector
- **Endpoints**: `https://apps.bea.gov/api/data`
- **Auth**: key_required — BEA_API_KEY (UserID) as a query parameter
- **Coverage**: NIPA national accounts: GDP, deflators, PCE and core, personal income and saving
- **Delay**: scheduled — at the BEA release calendar; advance/second/third GDP estimates (basis: docs)
- **Revisions**: GDP and PCE are revised in later releases; the refetch replaces the series (cache by frequency)
- **Automatic fallback**: none — no automatic fallback
- **Manual alternatives**: `fred`
- **Cache**: 12h `sources/bea.py:TTL`[Q] (ttl); 7d `sources/bea.py:TTL`[A] (ttl)
- **Rate limits**: 100 requests/minute, 100 MB/minute (BEA docs, not re-checked)
- **Storage / export / ASK**: sqlite_cache / allowed / public — domínio público (governo dos EUA); termos da API BEA
- **Declared exceptions**: none
- **Declared gaps**: none
- **Routes checked against ai_exposure**: `^/api/series/([A-Za-z0-9:%_.\-]+)$`
- **Fixtures**: none; gap: keyed; parse is interleaved with the NIPA table fetch
- **Canary**: none — keyed
- **Unverified**: rate

## EIA (Energy Information Administration) (`eia`)

- **Kind**: macro; SOURCES panel connector
- **Endpoints**: `https://api.eia.gov/v2`
- **Auth**: key_required — EIA_API_KEY as an api_key query parameter
- **Coverage**: WTI/Brent, Henry Hub, weekly stocks, retail gasoline/diesel, electricity
- **Delay**: scheduled — weekly petroleum status on Wednesdays; daily spot prices with a lag (basis: docs)
- **Revisions**: duplicate periods keep the last row; EIA revises weekly and monthly data in later releases
- **Automatic fallback**: none — none
- **Manual alternatives**: none
- **Cache**: 6h `sources/eia.py:TTL`[D] (ttl); 12h `sources/eia.py:TTL`[W] (ttl)
- **Rate limits**: none documented
- **Storage / export / ASK**: sqlite_cache / allowed / public — domínio público (governo dos EUA)
- **Declared exceptions**: none
- **Declared gaps**: none
- **Routes checked against ai_exposure**: `^/api/series/([A-Za-z0-9:%_.\-]+)$`
- **Fixtures**: `eia` (success, empty, revision, error)
- **Canary**: none — keyed
- **Unverified**: nothing flagged

## US Treasury FiscalData (`fiscaldata`)

- **Kind**: macro; SOURCES panel connector
- **Endpoints**: `https://api.fiscaldata.treasury.gov/services/api/fiscal_service`, `https://www.treasurydirect.gov/TA_WS/securities`
- **Auth**: none — open API, no key
- **Coverage**: Debt to the penny, TGA, average interest rates, Monthly Treasury Statement, Treasury auction results
- **Delay**: scheduled — debt daily with a business-day lag; auctions list lags 3–4 weeks, merged with TreasuryDirect's recent window (basis: code)
- **Revisions**: a repeated record_date keeps the last row; MTS is restated month by month
- **Automatic fallback**: none — auctions: TreasuryDirect covers FiscalData's lag (RECENT_DAYS = 45)
- **Manual alternatives**: none
- **Cache**: 6h `sources/fiscaldata.py:TTL`[D] (ttl); 12h `sources/fiscaldata.py:TTL`[M] (ttl); 30min `sources/treasury_auctions.py:TTL_RECENT` (ttl); 12h `sources/treasury_auctions.py:TTL_HIST` (ttl)
- **Rate limits**: none documented
- **Storage / export / ASK**: sqlite_cache / allowed / public — domínio público (governo dos EUA)
- **Declared exceptions**: none
- **Declared gaps**: none
- **Routes checked against ai_exposure**: `^/api/series/([A-Za-z0-9:%_.\-]+)$`, `^/api/auct/us$`
- **Fixtures**: `fiscaldata` (success, empty, revision, error)
- **Canary**: `fiscaldata`
- **Unverified**: nothing flagged

## CFTC Commitments of Traders (`cftc`)

- **Kind**: macro; SOURCES panel connector
- **Endpoints**: `https://publicreporting.cftc.gov/resource`
- **Auth**: none — Socrata public datasets, no key
- **Coverage**: Weekly futures-only positions: legacy, disaggregated, TFF; curated contract universe; every legacy contract (COTR)
- **Delay**: scheduled — reports dated the Tuesday, released on Friday (CFTC schedule) (basis: docs)
- **Revisions**: CFTC may re-release a report; the refetch replaces rows by report date
- **Automatic fallback**: none — none
- **Manual alternatives**: none
- **Cache**: 12h `sources/cftc.py:TTL` (ttl)
- **Rate limits**: Socrata throttles anonymous clients (unverified)
- **Storage / export / ASK**: sqlite_cache / allowed / public — domínio público (governo dos EUA)
- **Declared exceptions**: none
- **Declared gaps**: none
- **Routes checked against ai_exposure**: `^/api/cftc/screen$`, `^/api/cftc/cot$`
- **Fixtures**: none; older tests: test_cotscreen.py; gap: covered by test_cotscreen.py
- **Canary**: `cftc`
- **Unverified**: rate

## Banco Mundial (WDI) (`worldbank`)

- **Kind**: macro; SOURCES panel connector
- **Endpoints**: `https://api.worldbank.org/v2`
- **Auth**: none — open API
- **Coverage**: ~1 500 annual development indicators by country (SERIES WB:)
- **Delay**: scheduled — annual data; the latest year lands months later (basis: docs)
- **Revisions**: past years are revised silently; the series is cached 7 days and replaced whole
- **Automatic fallback**: none — no automatic fallback; DBnomics also carries World Bank data (manual)
- **Manual alternatives**: `dbnomics`
- **Cache**: 1d `sources/worldbank.py:DAY` (ttl (7 DAY, inline))
- **Rate limits**: none documented
- **Storage / export / ASK**: sqlite_cache / allowed / public — CC BY 4.0
- **Declared exceptions**: none
- **Declared gaps**: none
- **Routes checked against ai_exposure**: `^/api/series/([A-Za-z0-9:%_.\-]+)$`
- **Fixtures**: `worldbank` (success, empty, revision, error); older tests: test_wb_dbn.py
- **Canary**: `worldbank`
- **Unverified**: nothing flagged

## DBnomics (`dbnomics`)

- **Kind**: macro; SOURCES panel connector
- **Endpoints**: `https://api.db.nomics.world/v22`
- **Auth**: none — open API
- **Coverage**: Aggregator of ~90 providers (IMF, OECD, Eurostat, ECB, BIS, ILO…)
- **Delay**: scheduled — the provider's own cadence plus DBnomics's crawl lag (basis: docs)
- **Revisions**: DBnomics keeps provider revisions as new versions; this client reads the latest only
- **Automatic fallback**: none — none
- **Manual alternatives**: none
- **Cache**: 6h `sources/dbnomics.py:TTL`[D] (ttl); 12h `sources/dbnomics.py:TTL`[M] (ttl)
- **Rate limits**: none documented
- **Storage / export / ASK**: sqlite_cache / allowed / public — licence of each original provider; cite the source
- **Declared exceptions**: none
- **Declared gaps**: none
- **Routes checked against ai_exposure**: `^/api/series/([A-Za-z0-9:%_.\-]+)$`
- **Fixtures**: none; older tests: test_wb_dbn.py; gap: id resolution is network driven; covered by test_wb_dbn.py
- **Canary**: `dbnomics`
- **Unverified**: nothing flagged

## Eurostat (`eurostat`)

- **Kind**: macro; SOURCES panel connector
- **Endpoints**: `https://ec.europa.eu/eurostat/api/dissemination/sdmx/2.1`
- **Auth**: none — open API
- **Coverage**: EU and euro-area statistics: HICP, GDP, unemployment, rates, debt (SERIES ESTAT:)
- **Delay**: scheduled — Eurostat release calendar (basis: docs)
- **Revisions**: datasets are revised in place; the client reads the current vintage
- **Automatic fallback**: none — no automatic fallback
- **Manual alternatives**: `dbnomics`
- **Cache**: 6h `sources/sdmx.py:TTL`[D] (ttl); 7d `sources/sdmx.py:TTL`[A] (ttl)
- **Rate limits**: none documented
- **Storage / export / ASK**: sqlite_cache / allowed / public — reuse with citation (Decisão 2011/833/UE)
- **Declared exceptions**: none
- **Declared gaps**: none
- **Routes checked against ai_exposure**: `^/api/series/([A-Za-z0-9:%_.\-]+)$`
- **Fixtures**: none; older tests: test_sdmx_agencies.py; gap: covered by test_sdmx_agencies.py
- **Canary**: `eurostat`
- **Unverified**: nothing flagged

## OCDE (SDMX) (`oecd`)

- **Kind**: macro; SOURCES panel connector
- **Endpoints**: `https://sdmx.oecd.org/public/rest`
- **Auth**: none — open API
- **Coverage**: Composite leading indicators, inflation, quarterly GDP, unemployment, rates, Economic Outlook (SERIES OECD:)
- **Delay**: scheduled — OECD release calendar (basis: docs)
- **Revisions**: Economic Outlook and CLI are revised; the client reads the current vintage
- **Automatic fallback**: none — no automatic fallback
- **Manual alternatives**: `dbnomics`
- **Cache**: 12h `sources/sdmx.py:TTL`[M] (ttl)
- **Rate limits**: about 20 queries/minute and 60/hour (OECD); code gaps `OECD` 3.0s
- **Storage / export / ASK**: sqlite_cache / allowed / public — CC BY 4.0 on most data
- **Declared exceptions**: none
- **Declared gaps**: none
- **Routes checked against ai_exposure**: `^/api/series/([A-Za-z0-9:%_.\-]+)$`
- **Fixtures**: none; older tests: test_sdmx_agencies.py; gap: covered by test_sdmx_agencies.py
- **Canary**: `oecd`
- **Unverified**: nothing flagged

## BIS (Banco de Compensações Internacionais) (`bis`)

- **Kind**: macro; SOURCES panel connector
- **Endpoints**: `https://stats.bis.org/api/v1`
- **Auth**: none — open API (SDMX-JSON via the Accept header)
- **Coverage**: Policy rates of ~40 central banks, property prices, credit gaps, total credit, effective exchange rates
- **Delay**: scheduled — BIS release calendar (basis: docs)
- **Revisions**: datasets are revised in place; the client reads the current vintage
- **Automatic fallback**: none — no automatic fallback
- **Manual alternatives**: `dbnomics`
- **Cache**: 12h `sources/sdmx.py:TTL`[Q] (ttl)
- **Rate limits**: none documented
- **Storage / export / ASK**: sqlite_cache / allowed / public — free reuse with attribution
- **Declared exceptions**: none
- **Declared gaps**: none
- **Routes checked against ai_exposure**: `^/api/series/([A-Za-z0-9:%_.\-]+)$`, `^/api/rfr/em$`
- **Fixtures**: none; older tests: test_sdmx_agencies.py; gap: covered by test_sdmx_agencies.py
- **Canary**: `bis`
- **Unverified**: nothing flagged

## CoinGecko (`coingecko`)

- **Kind**: market_data; SOURCES panel connector
- **Endpoints**: `https://api.coingecko.com/api/v3`, `https://pro-api.coingecko.com/api/v3`
- **Auth**: key_optional — COINGECKO_API_KEY: Demo keys use the public host (x-cg-demo-api-key), Pro keys the pro host
- **Coverage**: Coin profiles, market caps, crypto monitor, global dominance
- **Delay**: delayed — about a minute for prices (CoinGecko docs) (basis: docs)
- **Revisions**: none: live values are re-read
- **Automatic fallback**: none — none
- **Manual alternatives**: none
- **Cache**: none declared; global_stats caches 300 s (argument default, not a constant)
- **Rate limits**: keyless: low limit; Demo about 30 calls/minute (CoinGecko docs, not re-checked); code gaps `CoinGecko` 1.0s
- **Storage / export / ASK**: sqlite_cache / personal_use / public — free plan: attribution 'Data by CoinGecko'
- **Declared exceptions**: none
- **Declared gaps**: none
- **Routes checked against ai_exposure**: `^/api/crypto/markets$`, `^/api/perps$`
- **Fixtures**: none; older tests: test_market_sources.py; gap: no pure parse function
- **Canary**: none — keyless but shares a tiny anonymous quota
- **Unverified**: rate, delay

## Coinbase Exchange (`coinbase`)

- **Kind**: market_data; SOURCES panel connector
- **Endpoints**: `https://api.exchange.coinbase.com/products/{pair}/candles`
- **Auth**: none — public market data
- **Coverage**: Daily candles for USD/EUR/GBP/USDC pairs, 300-candle windows
- **Delay**: realtime — the current UTC day's candle is partial (basis: code)
- **Revisions**: the open day's candle is rewritten at every refresh (INSERT OR REPLACE on the last 3 days)
- **Automatic fallback**: `kraken` (candles USD/EUR/GBP/USDC); `binance` (candles USD/EUR/GBP/USDC) — USD/EUR/GBP/USDC pairs: Coinbase, then Kraken, then Binance (crypto.refresh); candles only, not the SOURCES test ticker
- **Manual alternatives**: none
- **Cache**: 2min `sources/crypto.py:TTL` (ttl)
- **Rate limits**: documented public limit 10 requests/second (Coinbase docs, not re-checked); code gaps `Coinbase` 0.12s
- **Storage / export / ASK**: sqlite_cache / allowed / public — dados públicos de mercado; terms for storing were not reviewed (crypto.py)
- **Declared exceptions**: none
- **Declared gaps**: none
- **Routes checked against ai_exposure**: `^/api/prices/([A-Za-z0-9._^=\-]+)$`
- **Fixtures**: `crypto_exchanges` (success, empty, revision, error)
- **Canary**: `coinbase`
- **Unverified**: rate

## Binance (`binance`)

- **Kind**: market_data; SOURCES panel connector
- **Endpoints**: `https://api.binance.com/api/v3/klines`
- **Auth**: none — public market data
- **Coverage**: Daily candles for BRL/USDT/other quotes, up to 1000 days per call
- **Delay**: realtime — the current UTC day's candle is partial (basis: code)
- **Revisions**: the open day's candle is rewritten at every refresh
- **Automatic fallback**: `kraken` (candles USDT/CAD/JPY/CHF/AUD); `coinbase` (candles USDT/CAD/JPY/CHF/AUD); `coinbase` (candles BRL e demais) — BRL/other quotes: Binance, then Coinbase (Kraken lists no BRL pair); USDT/CAD/JPY/CHF/AUD: Binance, Kraken, Coinbase
- **Manual alternatives**: none
- **Cache**: 2min `sources/crypto.py:TTL` (ttl)
- **Rate limits**: request weight limits per IP (Binance docs, not re-checked); code gaps `Binance` 0.05s
- **Storage / export / ASK**: sqlite_cache / allowed / public — dados públicos de mercado; api.binance.com may be geo-blocked in some countries (unverified)
- **Declared exceptions**: none
- **Declared gaps**: none
- **Routes checked against ai_exposure**: `^/api/prices/([A-Za-z0-9._^=\-]+)$`
- **Fixtures**: `crypto_exchanges` (success, empty, revision, error)
- **Canary**: none — api.binance.com answers HTTP 451 from US-hosted CI runners (unverified); Coinbase is the canary for this route
- **Unverified**: rate, policy

## Kraken (`kraken`)

- **Kind**: market_data; SOURCES panel connector
- **Endpoints**: `https://api.kraken.com/0/public`
- **Auth**: none — public REST
- **Coverage**: Daily candles (last 720 days) for USD/EUR/GBP/USDT/USDC/CAD/JPY/CHF/AUD pairs, 24 h ticker
- **Delay**: realtime — the current UTC day's candle is partial (basis: code)
- **Revisions**: the open day's candle is rewritten at every refresh
- **Automatic fallback**: `binance` (candles USD/EUR/GBP/USDC); `coinbase` (candles USDT/CAD/JPY/CHF/AUD) — in the candles route only (crypto.refresh): after Kraken a USD pair tries Binance, a USDT pair tries Coinbase; the ticker has no fallback
- **Manual alternatives**: none
- **Cache**: 7d `sources/kraken.py:PAIRS_TTL` (ttl)
- **Rate limits**: roughly one call per second (module docstring); code gaps `Kraken` 1.0s
- **Storage / export / ASK**: sqlite_cache / allowed / public — dados públicos de mercado
- **Declared exceptions**: none
- **Declared gaps**: none
- **Routes checked against ai_exposure**: `^/api/prices/([A-Za-z0-9._^=\-]+)$`
- **Fixtures**: `kraken` (success, empty, revision, error)
- **Canary**: `kraken`
- **Unverified**: nothing flagged

## DefiLlama (`defillama`)

- **Kind**: market_data; SOURCES panel connector
- **Endpoints**: `https://api.llama.fi`, `https://stablecoins.llama.fi`, `https://yields.llama.fi`
- **Auth**: none — free public API; bridges and categories are Pro only (HTTP 402) and not used
- **Coverage**: DeFi TVL (total and by chain), protocols, stablecoins, DEX volume, fees/revenue, yield pools
- **Delay**: realtime — TVL is recomputed hourly or so by DefiLlama (not measured) (basis: unverified)
- **Revisions**: TVL history is recomputed by the provider; one point per day, the last of the day wins (parse_history)
- **Automatic fallback**: none — stale cache on failure
- **Manual alternatives**: none
- **Cache**: 1h `defi.py:TTL_TVL` (ttl); 30min `defi.py:TTL_CHAINS` (ttl); 30min `defi.py:TTL_PROTOCOLS` (ttl); 1h `defi.py:TTL_POOLS` (ttl); /protocols (~10 MB) and /pools (~11 MB) are reduced before caching, never stored raw
- **Rate limits**: none documented
- **Storage / export / ASK**: sqlite_cache / allowed / public — API pública gratuita (dados abertos DefiLlama)
- **Declared exceptions**: none
- **Declared gaps**: none
- **Routes checked against ai_exposure**: `^/api/defi/tvl$`, `^/api/defi/protocols$`
- **Fixtures**: `defillama` (success, empty, revision, error); older tests: test_defi.py
- **Canary**: `defillama`
- **Unverified**: delay

## alternative.me Fear & Greed (`altme`)

- **Kind**: market_data; SOURCES panel connector
- **Endpoints**: `https://api.alternative.me/fng/`
- **Auth**: none — free API; attribution 'Fonte: alternative.me' next to the data
- **Coverage**: Daily crypto Fear & Greed index (0–100) since 2018-02
- **Delay**: realtime — one value per UTC day, the open day's value moves; time_until_update tells the next change (basis: code)
- **Revisions**: today's value is overwritten while the day is open (the parser keeps one point per day)
- **Automatic fallback**: none — none
- **Manual alternatives**: none
- **Cache**: 1h `defi.py:TTL_FNG` (ttl)
- **Rate limits**: none documented
- **Storage / export / ASK**: sqlite_cache / allowed / public — atribuição à alternative.me
- **Declared exceptions**: none
- **Declared gaps**: none
- **Routes checked against ai_exposure**: `^/api/defi/fng$`
- **Fixtures**: `altme` (success, empty, revision, error)
- **Canary**: `altme`
- **Unverified**: nothing flagged

## Kalshi (`kalshi`)

- **Kind**: market_data; SOURCES panel connector
- **Endpoints**: `https://api.elections.kalshi.com/trade-api/v2`
- **Auth**: none — public market-data API, read only
- **Coverage**: Prediction markets: Fed/FOMC, CPI, GDP, jobs, Copom, politics, crypto — probabilities, book, history
- **Delay**: realtime — live quotes (basis: code)
- **Revisions**: quotes are overwritten; markets settle and drop out of the active list
- **Automatic fallback**: none — PRED shows both venues side by side; no automatic substitution
- **Manual alternatives**: `polymarket`
- **Cache**: 2min `sources/kalshi.py:EVENTS_TTL` (ttl); 1min `sources/kalshi.py:EVENT_TTL` (ttl); 1d `sources/kalshi.py:CATALOG_TTL` (ttl); 5min `sources/kalshi.py:HIST_TTL` (ttl); 1min `sources/kalshi.py:BOOK_TTL` (ttl)
- **Rate limits**: unverified
- **Storage / export / ASK**: sqlite_cache / allowed / public — API pública de dados de mercado
- **Declared exceptions**: none
- **Declared gaps**: none
- **Routes checked against ai_exposure**: `^/api/pred/markets$`
- **Fixtures**: `kalshi` (success, empty, revision, error); older tests: test_pred.py
- **Canary**: `kalshi`
- **Unverified**: rate

## Polymarket (previsões) (`polymarket`)

- **Kind**: market_data; SOURCES panel connector
- **Endpoints**: `https://gamma-api.polymarket.com`, `https://clob.polymarket.com`
- **Auth**: none — public Gamma / CLOB read APIs
- **Coverage**: Prediction markets: Fed, inflation, Brazil, politics, geopolitics, crypto — probabilities, book, history
- **Delay**: realtime — live quotes (basis: code)
- **Revisions**: quotes are overwritten; closed markets drop out
- **Automatic fallback**: none — PRED shows both venues; no automatic substitution
- **Manual alternatives**: `kalshi`
- **Cache**: 2min `sources/polymarket_gamma.py:LIST_TTL` (ttl); 1min `sources/polymarket_gamma.py:EVENT_TTL` (ttl); 5min `sources/polymarket_gamma.py:HIST_TTL` (ttl); 1min `sources/polymarket_gamma.py:BOOK_TTL` (ttl)
- **Rate limits**: unverified
- **Storage / export / ASK**: sqlite_cache / allowed / public — API pública Gamma/CLOB (negociação restrita em algumas jurisdições)
- **Declared exceptions**: none
- **Declared gaps**: none
- **Routes checked against ai_exposure**: `^/api/pred/markets$`
- **Fixtures**: `polymarket` (success, empty, revision, error); older tests: test_pred.py
- **Canary**: `polymarket`
- **Unverified**: rate

## Polymarket Perps (`pmperps`)

- **Kind**: market_data; SOURCES panel connector
- **Endpoints**: `https://api.perpetuals.polymarket.com/v1`
- **Auth**: none — public market data
- **Coverage**: Perpetuals: pre-IPO, stocks, indices, commodities, crypto — mark, oracle, funding, open interest, candles
- **Delay**: realtime — ticks cached 20 s (basis: code)
- **Revisions**: quotes are overwritten
- **Automatic fallback**: none — PERP lists both venues; no automatic substitution
- **Manual alternatives**: `hyperliquid`
- **Cache**: 1h `sources/pmperps.py:INSTR_TTL` (ttl); 20s `sources/pmperps.py:TICK_TTL` (ttl); 2min `sources/pmperps.py:BARS_TTL` (ttl)
- **Rate limits**: unverified
- **Storage / export / ASK**: sqlite_cache / allowed / public — API pública de dados de mercado
- **Declared exceptions**: none
- **Declared gaps**: none
- **Routes checked against ai_exposure**: `^/api/perps$`
- **Fixtures**: none; older tests: test_perps.py; gap: covered by test_perps.py
- **Canary**: `pmperps`
- **Unverified**: rate

## Hyperliquid (`hyperliquid`)

- **Kind**: market_data; SOURCES panel connector
- **Endpoints**: `https://api.hyperliquid.xyz/info`
- **Auth**: none — public info endpoint
- **Coverage**: Perpetuals on the main DEX and HIP-3 DEXes (stocks, indices, pre-IPO): mark, oracle, funding, candles; live order book (20 levels a side) and recent prints for DOM / TAS
- **Delay**: realtime — markets snapshot cached 40 s (the GMM payload polls every 60 s); order book 1 s and recent trades 4 s in memory (DOM / TAS) (basis: code)
- **Revisions**: quotes are overwritten; delisted markets are flagged
- **Automatic fallback**: none — PERP lists both venues; a stale snapshot of the same venue is served up to STALE_MAX old
- **Manual alternatives**: `pmperps`
- **Cache**: 40s `sources/hyperliquid.py:MARKETS_TTL` (ttl); 1h `sources/hyperliquid.py:DEXS_TTL` (ttl); 1s `sources/hyperliquid.py:BOOK_TTL` (ttl); 4s `sources/hyperliquid.py:TRADES_TTL` (ttl)
- **Rate limits**: 1200 weight per minute per IP (Hyperliquid docs)
- **Storage / export / ASK**: sqlite_cache / allowed / public — API pública (info); livro e negócios só em memória
- **Declared exceptions**: none
- **Declared gaps**: none
- **Routes checked against ai_exposure**: `^/api/perps$`, `^/api/dom/([A-Za-z0-9._\-]+)$`, `^/api/tas/([A-Za-z0-9._\-]+)$`
- **Fixtures**: `hyperliquid` (success, empty, revision, error); older tests: test_hyperliquid.py, test_orderbook.py
- **Canary**: `hyperliquid`
- **Unverified**: nothing flagged

## ForexFactory (não oficial) (`forexfactory`)

- **Kind**: calendar; SOURCES panel connector
- **Endpoints**: `https://nfs.faireconomy.media/ff_calendar_{week}.{ext}`, `https://www.forexfactory.com/calendar`
- **Auth**: none — unofficial weekly feed; no key
- **Coverage**: Weekly economic calendar for the G10 + China: time, impact, forecast, previous (no 'actual' column in the feed)
- **Delay**: scheduled — the week's file is published ahead; forecasts are updated by the provider (basis: docs)
- **Revisions**: 'previous' is revised by the provider between weeks; the client keeps no history
- **Automatic fallback**: none — CAL GLOBAL merges both feeds (globalcal.load): when one fails its rows are missing and the other's are shown; nothing is substituted
- **Manual alternatives**: `tradingview`
- **Cache**: 1h `globalcal.py:FF_TTL` (ttl)
- **Rate limits**: hard request limit: at most once an hour, no polling (globalcal.py comment)
- **Storage / export / ASK**: sqlite_cache / personal_use / public — feed não oficial — uso pessoal, não distribuir
- **Declared exceptions**: none
- **Declared gaps**: none
- **Routes checked against ai_exposure**: `^/api/calendar$`
- **Fixtures**: `forexfactory` (success, empty, revision, error)
- **Canary**: `forexfactory`
- **Unverified**: nothing flagged

## TradingView (não oficial) (`tradingview`)

- **Kind**: calendar; SOURCES panel connector
- **Endpoints**: `https://economic-calendar.tradingview.com/events`, `https://scanner.tradingview.com/{market}/scan`
- **Auth**: none — unofficial endpoints with Origin/Referer headers
- **Coverage**: Economic calendar of ~27 countries (actual, forecast, previous); equity screener of ~40 markets (GEQS); members of 19 equity indices (S&P 500, Nasdaq-100, DJIA, Russell 2000, 9 European, 6 Asia-Pacific) with delayed quotes, market cap, float shares and sector for IMAP (marketmap_us.py)
- **Delay**: realtime — actual values appear within minutes of the release (not measured) (basis: unverified)
- **Revisions**: 'previous' carries the revised prior value; the client keeps no history
- **Automatic fallback**: none — CAL GLOBAL merges both feeds (globalcal.load): when one fails its rows are missing and the other's are shown; nothing is substituted
- **Manual alternatives**: `forexfactory`
- **Cache**: none declared; calendar weeks cached in sqlite by globalcal.py; TTL not a constant here (unverified)
- **Rate limits**: unverified
- **Storage / export / ASK**: sqlite_cache / personal_use / public — endpoints não oficiais — uso pessoal, não distribuir
- **Declared exceptions**: none
- **Declared gaps**: none
- **Routes checked against ai_exposure**: `^/api/calendar$`, `^/api/geqs/meta$`, `^/api/mmap$`
- **Fixtures**: `tradingview` (success, empty, revision, error); older tests: test_global_calendar.py, test_geqs.py, test_marketmap_us.py, test_wsboards.py
- **Canary**: `tradingview_cal`
- **Unverified**: delay, rate, cache

## MOSPI (IPC Índia) (`mospi`)

- **Kind**: macro; read by the worker, no SOURCES panel row
- **Endpoints**: `https://api.mospi.gov.in/api/cpi`
- **Auth**: none — open API, no key
- **Coverage**: India CPI, All India Combined: 2012 base groups and subgroups (Jan-2013 to Dec-2025, series ended) and 2024 base COICOP 2018 divisions (from Jan-2025); indices and rates, no weights (hardcoded in wma_datasets.py)
- **Delay**: scheduled — monthly, about the 12th of the following month (basis: docs)
- **Revisions**: the provisional month (status P) is replaced by the final index a month later; recent months are re-read every 12 h
- **Automatic fallback**: none — none; a failed pull keeps the stale kv copy
- **Manual alternatives**: none
- **Cache**: 12h `sources/mospi.py:TTL` (ttl); 30d `sources/mospi.py:PAST_TTL` (ttl)
- **Rate limits**: at most 200 records per page
- **Storage / export / ASK**: sqlite_cache / allowed / personal — Government Open Data License – India; the route is personal only for ds=US.SPEND once the Second Measure panel feeds are installed (ai_exposure PUBLIC_WHEN)
- **Declared exceptions**: none
- **Declared gaps**: none
- **Routes checked against ai_exposure**: `^/api/econ/wma$`
- **Fixtures**: none; older tests: test_wma.py; gap: payload samples inside test_wma.py
- **Canary**: none — no canary yet
- **Unverified**: delay

## Statistics Bureau of Japan (CPI) (`statjp`)

- **Kind**: macro; read by the worker, no SOURCES panel row
- **Endpoints**: `https://www.stat.go.jp/data/cpi/2020/csv/zmi2020aa.csv`, `https://www.stat.go.jp/data/cpi/2025/csv/zmi2025aa.csv`
- **Auth**: none — public files
- **Coverage**: Japan CPI, all Japan, monthly: indices by group and item with yen weights, 2020 base (from Jan-2020) and 2025 base (from Jan-2025)
- **Delay**: scheduled — monthly, around the 20th of the following month (basis: docs)
- **Revisions**: files are replaced whole on each release
- **Automatic fallback**: none — none; net.cached_file keeps the previous file when a download fails
- **Manual alternatives**: none
- **Cache**: 12h `sources/statjp.py:TTL` (ttl)
- **Rate limits**: none documented
- **Storage / export / ASK**: sqlite_and_raw_cache / allowed / personal — Government of Japan Standard Terms of Use (attribution); the route is personal only for ds=US.SPEND once the Second Measure panel feeds are installed (ai_exposure PUBLIC_WHEN)
- **Declared exceptions**: none
- **Declared gaps**: none
- **Routes checked against ai_exposure**: `^/api/econ/wma$`
- **Fixtures**: none; older tests: test_wma.py; gap: CSV sample inside test_wma.py
- **Canary**: none — no canary yet
- **Unverified**: delay

## ONS UK (MM23, preços ao consumidor) (`onsuk`)

- **Kind**: macro; read by the worker, no SOURCES panel row
- **Endpoints**: `https://www.ons.gov.uk/file?uri=/economy/inflationandpriceindices/datasets/consumerpriceindices/current/mm23.csv`
- **Auth**: none — public file
- **Coverage**: UK consumer price indices dataset MM23 (~4 000 series): CPI and CPIH indices, rates, weights and the official contributions of each division (with the rounding effect)
- **Delay**: scheduled — monthly CPI release, mid-month (basis: docs)
- **Revisions**: the CSV is replaced whole on each release
- **Automatic fallback**: none — none; net.cached_file keeps the previous file when a download fails
- **Manual alternatives**: none
- **Cache**: 12h `sources/onsuk.py:TTL` (ttl)
- **Rate limits**: none documented
- **Storage / export / ASK**: sqlite_and_raw_cache / allowed / personal — Open Government Licence v3.0 (attribution); the route is personal only for ds=US.SPEND once the Second Measure panel feeds are installed (ai_exposure PUBLIC_WHEN)
- **Declared exceptions**: none
- **Declared gaps**: none
- **Routes checked against ai_exposure**: `^/api/econ/wma$`
- **Fixtures**: none; older tests: test_wma.py; gap: CSV sample inside test_wma.py
- **Canary**: none — no canary yet
- **Unverified**: delay

## US Census (varejo MRTS/MARTS) (`census_retail`)

- **Kind**: macro; read by the worker, no SOURCES panel row
- **Endpoints**: `https://www.census.gov/retail/mrts/www/mrtssales92-present.xlsx`, `https://www.census.gov/retail/marts/www/marts_current.xlsx`
- **Auth**: none — public files (api.census.gov needs a key; these files do not)
- **Coverage**: US monthly retail and food services sales by NAICS, not seasonally adjusted, US$ mn: MRTS history from 1992 plus the MARTS advance month
- **Delay**: scheduled — advance report about two weeks after the month; MRTS a month later (basis: docs)
- **Revisions**: advance → preliminary → revised in later reports, annual revision of the history; files are replaced whole
- **Automatic fallback**: none — none; net.cached_file keeps the previous file when a download fails
- **Manual alternatives**: none
- **Cache**: 12h `sources/census_retail.py:TTL` (ttl)
- **Rate limits**: none documented
- **Storage / export / ASK**: sqlite_and_raw_cache / allowed / personal — public domain (US federal government work); the route is personal only for ds=US.SPEND once the Second Measure panel feeds are installed (ai_exposure PUBLIC_WHEN)
- **Declared exceptions**: none
- **Declared gaps**: none
- **Routes checked against ai_exposure**: `^/api/econ/wma$`
- **Fixtures**: none; older tests: test_wma.py; gap: workbook cells inside test_wma.py
- **Canary**: none — no canary yet
- **Unverified**: delay

## Philadelphia Fed (SPF e Livingston) (`spf_philly`)

- **Kind**: macro; read by the worker, no SOURCES panel row
- **Endpoints**: `https://www.philadelphiafed.org/-/media/frbp/assets/surveys-and-data/survey-of-professional-forecasters/historical-data/medianlevel.xlsx`, `https://www.philadelphiafed.org/-/media/frbp/assets/surveys-and-data/livingston-survey/historical-data/medians.xlsx`
- **Auth**: none — public spreadsheets
- **Coverage**: US Survey of Professional Forecasters medians (real GDP, consumption, CPI, core CPI, unemployment, industrial production, housing starts, T-bill, T-bond; quarters and calendar years), mean recession probabilities, and Livingston Survey medians
- **Delay**: scheduled — SPF in February, May, August and November; Livingston in June and December (basis: docs)
- **Revisions**: each survey adds a row; the workbooks are replaced whole
- **Automatic fallback**: none — none
- **Manual alternatives**: none
- **Cache**: 1d `sources/spf_philly.py:TTL` (ttl)
- **Rate limits**: none documented
- **Storage / export / ASK**: sqlite_cache / allowed / public — dados públicos (Philadelphia Fed)
- **Declared exceptions**: none
- **Declared gaps**: none
- **Routes checked against ai_exposure**: `^/api/econ/ecfc$`, `^/api/econ/ecfc/history$`
- **Fixtures**: none; older tests: test_ecfc.py; gap: sheets built inside test_ecfc.py
- **Canary**: none — no canary yet
- **Unverified**: nothing flagged

## BCE (SPF e projeções dos especialistas) (`ecb_spf`)

- **Kind**: macro; read by the worker, no SOURCES panel row
- **Endpoints**: `https://data-api.ecb.europa.eu/service/data/SPF`, `https://data-api.ecb.europa.eu/service/data/MPD`
- **Auth**: none — open ECB Data Portal API
- **Coverage**: Euro area: ECB Survey of Professional Forecasters means (HICP, core HICP, real GDP, unemployment; point forecasts and probability bins) and Eurosystem/ECB staff macroeconomic projections (all exercises)
- **Delay**: scheduled — SPF quarterly (January, April, July, October); staff projections in March, June, September, December (basis: docs)
- **Revisions**: each round or exercise is a new vintage; older ones stay published
- **Automatic fallback**: none — none
- **Manual alternatives**: none
- **Cache**: 12h `sources/ecb_spf.py:TTL` (ttl)
- **Rate limits**: none documented
- **Storage / export / ASK**: sqlite_cache / allowed / public — dados públicos (BCE)
- **Declared exceptions**: none
- **Declared gaps**: none
- **Routes checked against ai_exposure**: `^/api/econ/ecfc$`, `^/api/econ/ecfc/history$`
- **Fixtures**: none; older tests: test_ecfc.py; gap: CSV rows inside test_ecfc.py
- **Canary**: none — no canary yet
- **Unverified**: nothing flagged

## OCDE (Economic Outlook) (`oecd_eo`)

- **Kind**: macro; read by the worker, no SOURCES panel row
- **Endpoints**: `https://sdmx.oecd.org/public/rest/data/OECD.ECO.MAD,DSD_EO@DF_EO,`
- **Auth**: none — open OECD SDMX API
- **Coverage**: OECD Economic Outlook projections and history for about 58 areas (GDP and demand components, inflation, unemployment, current account, fiscal balance and debt, policy, short and long rates, exchange rates), annual and quarterly
- **Delay**: scheduled — two editions a year (June and December) (basis: docs)
- **Revisions**: each edition replaces the dataflow
- **Automatic fallback**: none — none
- **Manual alternatives**: none
- **Cache**: 1d `sources/oecd_eo.py:TTL` (ttl); 7d `sources/oecd_eo.py:COVERAGE_TTL` (ttl)
- **Rate limits**: about 20 queries a minute and 60 an hour per IP; paced by the OECD gap of sources/oecd.py
- **Storage / export / ASK**: sqlite_cache / allowed / public — dados públicos (OCDE)
- **Declared exceptions**: none
- **Declared gaps**: none
- **Routes checked against ai_exposure**: `^/api/econ/ecfc$`, `^/api/econ/ecfc/countries$`
- **Fixtures**: none; older tests: test_ecfc.py; gap: CSV inside test_ecfc.py
- **Canary**: none — no canary yet
- **Unverified**: nothing flagged

## Comissão Europeia (AMECO) (`ameco`)

- **Kind**: macro; read by the worker, no SOURCES panel row
- **Endpoints**: `https://ec.europa.eu/economy_finance/db_indicators/ameco/documents/ameco0.zip`
- **Auth**: none — public bulk file
- **Coverage**: European Commission forecasts and history (EU members, euro area and about 15 other economies): real GDP and demand components, CPI/HICP, unemployment, current account, budget balance, government debt
- **Delay**: scheduled — spring (May) and autumn (November) forecasts (basis: docs)
- **Revisions**: each forecast replaces the whole file
- **Automatic fallback**: none — none
- **Manual alternatives**: none
- **Cache**: 7d `sources/ameco.py:TTL` (ttl)
- **Rate limits**: none documented
- **Storage / export / ASK**: sqlite_and_raw_cache / allowed / public — dados públicos (Comissão Europeia)
- **Declared exceptions**: none
- **Declared gaps**: none
- **Routes checked against ai_exposure**: `^/api/econ/ecfc$`, `^/api/econ/ecfc/countries$`
- **Fixtures**: none; older tests: test_ecfc.py; gap: zip built inside test_ecfc.py
- **Canary**: none — no canary yet
- **Unverified**: nothing flagged

## NY Fed (modelo de recessão) (`recession`)

- **Kind**: macro; read by the worker, no SOURCES panel row
- **Endpoints**: `https://www.newyorkfed.org/medialibrary/media/research/capital_markets/allmonth.xls`
- **Auth**: none — public spreadsheet
- **Coverage**: New York Fed yield-curve model: probability of a US recession twelve months ahead (monthly); market lookups go through sources/polymarket_gamma.py and sources/kalshi.py
- **Delay**: scheduled — monthly, after the month's Treasury yields (basis: docs)
- **Revisions**: the whole file is replaced; past probabilities follow revised yields
- **Automatic fallback**: none — none
- **Manual alternatives**: none
- **Cache**: 1d `sources/recession.py:TTL` (ttl)
- **Rate limits**: none documented
- **Storage / export / ASK**: sqlite_cache / allowed / public — dados públicos (NY Fed)
- **Declared exceptions**: none
- **Declared gaps**: none
- **Routes checked against ai_exposure**: `^/api/econ/ecfc$`
- **Fixtures**: none; older tests: test_ecfc.py; gap: formula and rows inside test_ecfc.py
- **Canary**: none — no canary yet
- **Unverified**: nothing flagged

## OCDE TiVA e comércio de bens (sti-public, BIMTS, IMTS) (`oecd_tiva`)

- **Kind**: macro; read by the worker, no SOURCES panel row
- **Endpoints**: `https://sdmx.oecd.org/sti-public/rest`, `https://sdmx.oecd.org/public/rest/data/OECD.SDD.TPS,DSD_IMTS@DF_IMTS,`, `https://sdmx.oecd.org/public/rest/data/OECD.SDD.TPS,DSD_BIMTS@DF_BIMTS_HS2017_2D,`
- **Auth**: none — open API (SDMX-CSV answers)
- **Coverage**: Trade in Value Added 2026 edition (IMGRVA, EXGRVA, MAINLV: 124 areas x 80 ISIC Rev.4 activities, 1995-2024) from the sti-public host; BIMTS HS2 balanced bilateral goods trade 1995-2024 and IMTS monthly goods totals (SA/NSA) from the public host (ECTR)
- **Delay**: scheduled — TiVA: one edition a year (2026 edition ends in 2024); BIMTS yearly; IMTS monthly, about 1-2 months after the month (basis: docs)
- **Revisions**: a TiVA edition replaces the whole history: the kv keys carry the dataflow version; IMTS months are revised and refetched every 12 h
- **Automatic fallback**: none — none; a stale kv copy is served when a refresh fails
- **Manual alternatives**: none
- **Cache**: 30d `sources/oecd_tiva.py:TTL` (ttl); 7d `sources/oecd_tiva.py:STRUCT_TTL` (ttl); 12h `sources/oecd_tiva.py:IMTS_TTL` (ttl); cubes stored compactly in kv (ectr:tiva:v<version>:…), about 60-250 KB each; the server itself sends Cache-Control max-age=2592000
- **Rate limits**: about 20 queries/minute and 60/hour per IP (OECD); paced 3 s under the same 'OECD' name as sources/oecd.py; code gaps `OECD` 3.0s
- **Storage / export / ASK**: sqlite_cache / allowed / public — OECD terms: CC BY 4.0 for most data, cite the OECD
- **Declared exceptions**: none
- **Declared gaps**: none
- **Routes checked against ai_exposure**: `^/api/econ/trade/va$`, `^/api/econ/trade/vasectors$`, `^/api/econ/trade/concentration$`
- **Fixtures**: none; older tests: test_ectr.py; gap: inline payloads in test_ectr.py
- **Canary**: none — no canary yet
- **Unverified**: nothing flagged

## FMI IMTS (comércio de bens por parceiro) (`imf_imts`)

- **Kind**: macro; read by the worker, no SOURCES panel row
- **Endpoints**: `https://api.imf.org/external/sdmx/2.1/data/IMF.STA,IMTS`
- **Auth**: none — open API (SDMX 2.1, CSV answers)
- **Coverage**: Goods exports FOB / imports CIF by partner for about 227 reporters: annual from 1948, monthly from 1971 (ECTR latest, history, concentration)
- **Delay**: scheduled — updated about monthly; the latest month lags about three months (2026-M07 on 2026-12-03) (basis: docs)
- **Revisions**: months are revised by the reporters; refetched daily (monthly) or weekly (annual)
- **Automatic fallback**: none — none; a stale kv copy is served when a refresh fails
- **Manual alternatives**: none
- **Cache**: 1d `sources/imf_imts.py:TTL` (ttl); 7d `sources/imf_imts.py:ANNUAL_TTL` (ttl)
- **Rate limits**: none documented
- **Storage / export / ASK**: sqlite_cache / allowed / public — IMF copyright: free reuse with citation (imf.org/external/terms.htm)
- **Declared exceptions**: none
- **Declared gaps**: none
- **Routes checked against ai_exposure**: `^/api/econ/trade/history$`, `^/api/econ/trade/latest$`, `^/api/econ/trade/concentration$`
- **Fixtures**: none; older tests: test_ectr.py; gap: inline payloads in test_ectr.py
- **Canary**: none — no canary yet
- **Unverified**: nothing flagged

## US Census (comércio de bens por país, country.xlsx) (`census_trade`)

- **Kind**: macro; read by the worker, no SOURCES panel row
- **Endpoints**: `https://www.census.gov/foreign-trade/balance/country.xlsx`
- **Auth**: none — public workbook (the Census data API needs a key; this file does not)
- **Coverage**: US goods imports and exports by partner country and group, monthly, USD million, 1985 onwards (ECTR latest)
- **Delay**: scheduled — with the monthly FT-900 release, about five weeks after the month (basis: docs)
- **Revisions**: the workbook is rewritten with each release (annual revisions in June); refetched daily
- **Automatic fallback**: none — none; a stale kv copy is served when a refresh fails
- **Manual alternatives**: none
- **Cache**: 1d `sources/census_trade.py:TTL` (ttl)
- **Rate limits**: none documented
- **Storage / export / ASK**: sqlite_cache / allowed / public — US government work, public domain
- **Declared exceptions**: none
- **Declared gaps**: none
- **Routes checked against ai_exposure**: `^/api/econ/trade/latest$`
- **Fixtures**: none; older tests: test_ectr.py; gap: workbook built inside test_ectr.py
- **Canary**: none — no canary yet
- **Unverified**: nothing flagged

## FXStreet (não oficial) (`fxstreet`)

- **Kind**: calendar; read by the worker, no SOURCES panel row
- **Endpoints**: `https://calendar-api.fxstreet.com/en/api/v1/eventDates/{from}/{to}`, `https://calendar-api.fxstreet.com/en/api/v1/events/{id}/historical`, `https://calendar-api.fxstreet.com/en/api/v1/events/{id}`, `https://www.fxstreet.com/economic-calendar`
- **Auth**: none — unofficial endpoints of the fxstreet.com calendar page; answer only with the www.fxstreet.com Origin/Referer (401 without); no key
- **Coverage**: Economic calendar of ~49 countries (EMU = euro area, UK), past and future weeks: actual, consensus, previous, revised, preliminary flag, reference period and type, 4-level volatility, unit and scale, category, tentative/all-day flags; per-indicator release history back to ~2013 with FXStreet's own standardised deviation (ratioDeviation)
- **Delay**: realtime — actual values appear within minutes of the release (not measured) (basis: unverified)
- **Revisions**: 'previous' stays the prior as first reported and 'revised' carries its revision by the release; the history keeps both per release
- **Automatic fallback**: none — CAL with feeds=all merges the three feeds (globalcal.load): when one fails its rows are missing and the others' are shown; nothing is substituted
- **Manual alternatives**: `tradingview`, `forexfactory`
- **Cache**: 7d `sources/fxstreet_calendar.py:TTL_META` (ttl); 6h `sources/fxstreet_calendar.py:TTL_HISTORY` (ttl); calendar weeks cached in sqlite by globalcal.py with TradingView's rule (20 min current week, 3 h ahead, 24 h past)
- **Rate limits**: none documented
- **Storage / export / ASK**: sqlite_cache / personal_use / public — endpoints não oficiais — uso pessoal, não distribuir
- **Declared exceptions**: none
- **Declared gaps**: none
- **Routes checked against ai_exposure**: `^/api/calendar$`, `^/api/calendar/event$`
- **Fixtures**: none; older tests: test_ecocal.py; gap: inline payloads in test_ecocal.py (trimmed live answers of 2026-12-03)
- **Canary**: none — no canary yet
- **Unverified**: delay

## University of Michigan Surveys of Consumers (`umich`)

- **Kind**: macro; read by the worker, no SOURCES panel row
- **Endpoints**: `https://www.sca.isr.umich.edu/files/tbmics.csv`, `https://data.sca.isr.umich.edu/data-archive/mine.php`, `https://data.sca.isr.umich.edu/subset/output.php`
- **Auth**: none — public CSV files and the survey's own data-archive and subset forms (POST), no key
- **Coverage**: US consumer sentiment (ICS, ICC, ICE) since 1952, 39 survey variables with every answer share monthly from 1978 (quarterly and yearly too), and their main statistic by region, age, income, gender and education (ECST)
- **Delay**: scheduled — preliminary on the 2nd Friday of the month, final two weeks later; the data archive and the subsets 4 weeks after the final reading (embargo) (basis: docs)
- **Revisions**: the preliminary month is replaced by the final reading; each refresh re-reads the whole table
- **Automatic fallback**: none — none automatic; FRED's UMCSENT and MICH copies (one month later) are separate ECST rows
- **Manual alternatives**: none
- **Cache**: 12h `sources/umich.py:TTL` (ttl)
- **Rate limits**: none documented
- **Storage / export / ASK**: sqlite_and_raw_cache / personal_use / public — Surveys of Consumers agreement: internal, non-commercial use with the attribution, no redistribution
- **Declared exceptions**: none
- **Declared gaps**: none
- **Routes checked against ai_exposure**: `^/api/econ/wes/table$`, `^/api/econ/wes/series$`
- **Fixtures**: none; older tests: test_umich.py, test_wes.py; gap: parsers and fetchers covered by test_umich.py with real rows inline
- **Canary**: none — no scheduled canary
- **Unverified**: nothing flagged

## federalreserve.gov (FOMC statements, minutes, speeches, testimony) (`fed_communications`)

- **Kind**: news; read by the worker, no SOURCES panel row
- **Endpoints**: `https://www.federalreserve.gov/feeds/press_monetary.xml`, `https://www.federalreserve.gov/feeds/speeches.xml`, `https://www.federalreserve.gov/feeds/testimony.xml`, `https://www.federalreserve.gov/json/ne-speeches.json`, `https://www.federalreserve.gov/json/ne-testimony.json`, `https://www.federalreserve.gov/monetarypolicy/fomccalendars.htm`, `https://www.federalreserve.gov/monetarypolicy/fomchistorical{year}.htm`
- **Auth**: none — public pages, RSS feeds and the JSON lists the site's own archive pages read
- **Coverage**: FOMC statements and minutes (calendar page: about the last 5 years; yearly historical pages before that) and Board speeches and testimony since 2006 (RSS + JSON archive); the text of each page, scored by FEDS' hawkish/dovish lexicon (fedsent_lexicon.py)
- **Delay**: scheduled — statements on the last day of an FOMC meeting, minutes three weeks later, speeches and testimony as delivered; lists re-read every 3 h (basis: code)
- **Revisions**: a published document does not change: its text is kept for good; a new lexicon version re-scores the cached texts without downloading them again
- **Automatic fallback**: none — stale list when a feed or page fails (named in errors); documents not downloaded yet stay pending (null score), never zero
- **Manual alternatives**: none
- **Cache**: 3h `sources/fedfeeds.py:TTL` (feeds and the FOMC calendar page); 12h `sources/fedfeeds.py:ARCHIVE_TTL` (JSON speech / testimony lists); 30d `sources/fedfeeds.py:HIST_TTL` (a closed year's FOMC historical page); 3650d `sources/fedfeeds.py:DOC_TTL` (document text); 20min `fedsent.py:HUB_CAL_TTL` (BECO calendar block); 3h `fedsent.py:HUB_NOWCAST_TTL` (BECO nowcast block); kv fedsent:list:* (lists), fedsent:doc:v1:<url> (text), fedsent:sum:<lexicon version>:<url> (scores), beco:* (hub blocks); the background download reads at most BACKFILL_WORKERS=3 pages at a time with a 0.25 s pause each
- **Rate limits**: none documented
- **Storage / export / ASK**: sqlite_cache / allowed / public — US federal government works, public domain
- **Declared exceptions**: none
- **Declared gaps**: none
- **Routes checked against ai_exposure**: `^/api/econ/fedsent$`, `^/api/econ/fedsent/doc$`, `^/api/econ/beco$`
- **Fixtures**: none; older tests: test_fedsent.py; gap: trimmed real pages inline in test_fedsent.py (calendar, historical, RSS, JSON, statement, minutes, speech)
- **Canary**: none — no canary yet: FEDS shows each list's error and the pending count
- **Unverified**: nothing flagged

## adsb.lol (`adsblol`)

- **Kind**: alt; SOURCES panel connector
- **Endpoints**: `https://api.adsb.lol`
- **Auth**: none — free API; the operator warns that keys will be required in the future
- **Coverage**: Aircraft from volunteer ADS-B/MLAT receivers: only where receivers are
- **Delay**: realtime — live positions (basis: code)
- **Revisions**: positions are overwritten; trails kept up to AIR trail hours
- **Automatic fallback**: none — the user selects the provider (src=); no automatic switch
- **Manual alternatives**: `opensky`
- **Cache**: 10min `aircraft.py:TRAIL_GAP` (trail spacing)
- **Rate limits**: 4/s, 60/min, 500/day (x-ratelimit headers, module docstring)
- **Storage / export / ASK**: live_stream / allowed / public — ODbL 1.0: attribution; a watched flag is dropped by REDACT
- **Declared exceptions**: none
- **Declared gaps**: none
- **Routes checked against ai_exposure**: `^/api/air/aircraft$`
- **Fixtures**: none; older tests: test_aircraft.py; gap: covered by test_aircraft.py
- **Canary**: `adsblol`
- **Unverified**: nothing flagged

## AISStream (`aisstream`)

- **Kind**: alt; SOURCES panel connector
- **Endpoints**: `wss://stream.aisstream.io/v0/stream`
- **Auth**: key_required — AISSTREAM_API_KEY sent inside the WebSocket subscription (never to a browser)
- **Coverage**: Live AIS positions from volunteer receivers: Brazilian ports; no cargo detail, gaps offshore
- **Delay**: realtime — live messages, no replay of missed ones (basis: code)
- **Revisions**: positions are overwritten; trails kept
- **Automatic fallback**: none — none
- **Manual alternatives**: none
- **Cache**: 2min `vessels.py:VIEW_TTL` (ttl)
- **Rate limits**: 3 connections per account and per IP; subscription resend at most 1/s (module docstring)
- **Storage / export / ASK**: live_stream / allowed / public — termos AISStream (grátis, sem garantia)
- **Declared exceptions**: none
- **Declared gaps**: none
- **Routes checked against ai_exposure**: `^/api/ship/vessels$`
- **Fixtures**: none; older tests: test_vessels.py; gap: covered by test_vessels.py
- **Canary**: none — keyed
- **Unverified**: nothing flagged

## OpenSky Network (`opensky`)

- **Kind**: alt; SOURCES panel connector
- **Endpoints**: `https://opensky-network.org/api`, `https://auth.opensky-network.org/auth/realms/opensky-network/protocol/openid-connect/token`
- **Auth**: key_required — OPENSKY_PERMISSION (reference of the written agreement); OAuth client id/secret optional
- **Coverage**: Aircraft states; use requires the operator's written permission
- **Delay**: realtime — live states; anonymous access is rate limited (basis: docs)
- **Revisions**: positions are overwritten
- **Automatic fallback**: none — the user selects the provider (src=); no automatic switch
- **Manual alternatives**: `adsblol`
- **Cache**: none declared; AIR region cache in aircraft.py
- **Rate limits**: per-account credit limits (OpenSky docs, not re-checked)
- **Storage / export / ASK**: live_stream / personal_use / public — termos OpenSky
- **Declared exceptions**: none
- **Declared gaps**: none
- **Routes checked against ai_exposure**: `^/api/air/aircraft$`
- **Fixtures**: none; older tests: test_aircraft.py; gap: covered by test_aircraft.py
- **Canary**: none — keyed / permission required
- **Unverified**: rate

## FactSet (Overview Report Builder) (`factset`)

- **Kind**: market_data; SOURCES panel connector
- **Endpoints**: `https://api.factset.com/report/overview/v1`
- **Auth**: key_required — FACTSET_USERNAME_SERIAL + FACTSET_API_KEY as HTTP Basic; the key is tied to the user's IP allowlist and never synced into the vault
- **Coverage**: Annual financial highlights (actuals + broker-majority consensus estimates) for B3 and US stocks; only /financial-highlights is licensed to the user (other endpoints answer 403)
- **Delay**: scheduled — consensus is refreshed by FactSet; the worker caches 15 minutes in memory (basis: code)
- **Revisions**: an estimate period becomes an actual when the company reports; the next fetch shows the new column kind and value
- **Automatic fallback**: none — none: no FactSet-free substitute is offered for the consensus columns (they stay blank)
- **Manual alternatives**: none
- **Cache**: 15min `factset.py:TTL_S` (ttl); 200s `factset.py:MAX_ENTRIES` (memory entries); process memory only; it dies with the worker (the only sqlite trace of a call is net.py's per-month request counter, kv quota:FactSet:<month>, a plain number)
- **Rate limits**: 20 requests/second (factset.py docstring)
- **Storage / export / ASK**: memory_only / forbidden / never — display only, with the declared exceptions and gaps below: the FactSet routes never store, export or answer ASK or MCP; Cache-Control: no-store on every route; the UI keeps FactSet columns out of CSV and SNAP (code review, pinned by the list of UI files in test_sources_inventory_policy.py)
- **Declared exceptions**: `dcf_consensus_seed`: the DCF 'Consenso' button (valuation.ts) copies FactSet-derived drivers (revenue growth, EBIT margin, D&A and capex % of revenue; banks: ROE and payout) into the case's assumption cells. Once copied they are the user's own assumptions: they can be saved (dcf_case), exported (CSV/SNAP) and read by ASK with the portfolio consent — user decision 2026-11-10 (allowed; the UI toast says the values are now the user's own assumptions)
- **Declared gaps**: `local_non_browser_clients`: any local non-browser client (curl, Excel WEBSERVICE, notebooks via pbb.get) can read /api/factset/*: app.refusal only refuses a non-loopback Host and cross-site browser requests, so a request without Sec-Fetch-Site passes. The routes are still class never for ASK and excluded from the MCP bridge — user decision 2026-11-10 (keep open and document); `snapshots_no_server_filter`: snapshots.save has no server-side licence filter: the UI keeping FactSet columns out of SNAP is the only guard — declared gap (C09); not decided yet
- **Routes checked against ai_exposure**: `^/api/factset/status$`, `^/api/factset/fh/([A-Za-z0-9.\-]+)$`, `^/api/factset/consensus/([A-Za-z0-9.\-]+)$`, `^/api/factset/forward$`
- **Fixtures**: `factset` (success, empty, revision, error); older tests: test_factset.py
- **Canary**: none — keyed and licensed: the canary never calls it
- **Unverified**: nothing flagged

## Anthropic (Claude) (`anthropic`)

- **Kind**: ai; SOURCES panel connector
- **Endpoints**: `https://api.anthropic.com/v1`
- **Auth**: key_required — ANTHROPIC_API_KEY as x-api-key; stays in the worker
- **Coverage**: ASK assistant, document and news summaries, filing questions, natural-language SQL
- **Delay**: realtime — streamed answers (basis: code)
- **Revisions**: not applicable
- **Automatic fallback**: none — none: ASK is off without the key
- **Manual alternatives**: none
- **Cache**: none declared; conversations are stored in sqlite (class never for ASK itself)
- **Rate limits**: per-key limits of the user's plan; the worker's daily spend ceiling checks past spend only (audit A09)
- **Storage / export / ASK**: sqlite_cache / not_applicable / never — receives the user's prompts and the tool results ai_exposure allows; never receives never-class data
- **Declared exceptions**: none
- **Declared gaps**: none
- **Routes checked against ai_exposure**: `^/api/ai/status$`, `^/api/ai/conv$`
- **Fixtures**: none; older tests: test_ai.py, test_ai_exposure.py; gap: provider, not a data source
- **Canary**: none — keyed, paid
- **Unverified**: rate

## OpenAI (GPT) (`openai`)

- **Kind**: ai; SOURCES panel connector
- **Endpoints**: `https://api.openai.com/v1`
- **Auth**: key_required — OPENAI_API_KEY as a Bearer token; stays in the worker
- **Coverage**: the same AI features as Anthropic when chosen as the provider (ASK, summaries, filing questions, natural-language SQL); no web search
- **Delay**: realtime — streamed answers (basis: code)
- **Revisions**: not applicable
- **Automatic fallback**: none — none: the AI features are off without the active provider's key
- **Manual alternatives**: none
- **Cache**: none declared; requests are sent with store=false; conversations are stored in sqlite (class never for ASK itself)
- **Rate limits**: per-key limits of the user's plan; every call reserves its worst-case cost against the worker's daily ceiling
- **Storage / export / ASK**: sqlite_cache / not_applicable / never — receives the user's prompts and the tool results ai_exposure allows, only after the user's consent for this provider; never receives never-class data
- **Declared exceptions**: none
- **Declared gaps**: none
- **Routes checked against ai_exposure**: `^/api/ai/status$`, `^/api/ai/conv$`
- **Fixtures**: none; older tests: test_ai_openai.py; gap: provider, not a data source
- **Canary**: none — keyed, paid
- **Unverified**: rate

## ECB (câmbio de referência e curva de juros) (`ecb`)

- **Kind**: macro; read by the worker, no SOURCES panel row
- **Endpoints**: `https://data-api.ecb.europa.eu/service/data/EXR`, `https://data-api.ecb.europa.eu/service/data/YC`
- **Auth**: none — open SDMX API
- **Coverage**: Euro reference rates (daily fixing) and the euro-area yield curve
- **Delay**: scheduled — reference rates at about 16:00 CET on TARGET business days (basis: docs)
- **Revisions**: fixings are not revised
- **Automatic fallback**: none — none
- **Manual alternatives**: none
- **Cache**: none declared; cached by the callers (curves.py, fx.py)
- **Rate limits**: none documented
- **Storage / export / ASK**: sqlite_cache / allowed / public — free reuse with citation
- **Declared exceptions**: none
- **Declared gaps**: none
- **Routes checked against ai_exposure**: `^/api/curve/([A-Za-z]{2})$`
- **Fixtures**: `ecb` (success, empty, revision, error); older tests: test_curves.py, test_fx.py
- **Canary**: `ecb`
- **Unverified**: nothing flagged

## Wikipedia (GICS do S&P 500) (`wikipedia_gics`)

- **Kind**: market_data; read by the worker, no SOURCES panel row
- **Endpoints**: `https://en.wikipedia.org/w/api.php`
- **Auth**: none — public MediaWiki API; no key
- **Coverage**: GICS sector and sub-industry of the S&P 500 members (community-maintained table; no weights, no prices)
- **Delay**: irregular — edited by volunteers within days of an index change (basis: unverified)
- **Revisions**: the table is overwritten on each refresh; members not yet listed fall back to TradingView's sector
- **Automatic fallback**: none — a failed refresh keeps the last cached table; with none, sectors come from TradingView's own classification (marketmap_us.TV_TO_GICS)
- **Manual alternatives**: none
- **Cache**: 7d `marketmap_us.py:GICS_TTL` (ttl)
- **Rate limits**: none documented
- **Storage / export / ASK**: sqlite_cache / allowed / public — CC BY-SA
- **Declared exceptions**: none
- **Declared gaps**: none
- **Routes checked against ai_exposure**: `^/api/mmap$`
- **Fixtures**: none; older tests: test_marketmap_us.py; gap: wikitext table parsing covered by test_marketmap_us.py, no 4-case fixture yet
- **Canary**: `wikipedia_gics`
- **Unverified**: delay

## US Treasury par yield curve (`ust`)

- **Kind**: macro; read by the worker, no SOURCES panel row
- **Endpoints**: `https://home.treasury.gov/resource-center/data-chart-center/interest-rates/daily-treasury-rates.csv/`
- **Auth**: none — public CSV
- **Coverage**: Daily par yield curve rates, nominal and real
- **Delay**: eod — published each business day around 15:30 ET (basis: docs)
- **Revisions**: a published daily curve is not revised (unverified)
- **Automatic fallback**: none — no automatic fallback; FRED has DGS series
- **Manual alternatives**: `fred`
- **Cache**: none declared; cached by curves.py
- **Rate limits**: none documented
- **Storage / export / ASK**: sqlite_cache / allowed / public — domínio público
- **Declared exceptions**: none
- **Declared gaps**: none
- **Routes checked against ai_exposure**: `^/api/curve/([A-Za-z]{2})$`
- **Fixtures**: `ust` (success, empty, revision, error); older tests: test_curves.py
- **Canary**: `ust`
- **Unverified**: revision

## BCB Olinda (PTAX, Focus, leilões) (`bcb_olinda`)

- **Kind**: macro; read by the worker, no SOURCES panel row
- **Endpoints**: `https://olinda.bcb.gov.br/olinda/servico`, `https://olinda.bcb.gov.br/olinda/servico/leiloes_selic/versao/v1/odata`
- **Auth**: none — open OData
- **Coverage**: PTAX bulletins, Focus market expectations, Selic (Tesouro) auction results
- **Delay**: scheduled — PTAX four daily bulletins; Focus every Monday; auction results the afternoon of the auction (basis: docs)
- **Revisions**: Focus keeps every survey date; the client reads by date. Auction results of closed years do not change
- **Automatic fallback**: none — none
- **Manual alternatives**: none
- **Cache**: 3h `focus.py:TTL` (ttl); 2h `sources/selic_leiloes.py:TTL_CURRENT` (ttl); 7d `sources/selic_leiloes.py:TTL_PAST` (ttl)
- **Rate limits**: none documented
- **Storage / export / ASK**: sqlite_cache / allowed / public — dados abertos
- **Declared exceptions**: none
- **Declared gaps**: none
- **Routes checked against ai_exposure**: `^/api/focus/summary$`
- **Fixtures**: none; older tests: test_focus.py, test_auctions.py; gap: covered by test_focus.py / test_auctions.py
- **Canary**: `bcb_focus`
- **Unverified**: nothing flagged

## bcb.gov.br (Copom) (`bcb_site`)

- **Kind**: calendar; read by the worker, no SOURCES panel row
- **Endpoints**: `https://www.bcb.gov.br/api/servico/sitebcb/copom/comunicados`, `https://www.federalreserve.gov/monetarypolicy/fomccalendars.htm`, `https://www.bankofengland.co.uk/rss/news`, `https://www.boj.or.jp/en/rss/whatsnew.xml`
- **Auth**: none — public site APIs / page
- **Coverage**: Copom calendar, statements and minutes; FOMC meeting calendar (page scrape); Bank of England and Bank of Japan policy communication feeds (KRNS listener)
- **Delay**: scheduled — Copom calendar published by June of the previous year (basis: docs)
- **Revisions**: calendar comunicados can be replaced; the client reads the latest
- **Automatic fallback**: none — none
- **Manual alternatives**: none
- **Cache**: 6h `cbank.py:TTL` (ttl); 30d `cbank.py:DOC_TTL` (ttl)
- **Rate limits**: none documented
- **Storage / export / ASK**: sqlite_cache / allowed / public — dados públicos
- **Declared exceptions**: none
- **Declared gaps**: none
- **Routes checked against ai_exposure**: `^/api/cenb$`
- **Fixtures**: none; older tests: test_cbank.py; gap: covered by test_cbank.py
- **Canary**: `bcb_site`
- **Unverified**: nothing flagged

## IBGE (calendário de divulgações) (`ibge`)

- **Kind**: calendar; read by the worker, no SOURCES panel row
- **Endpoints**: `https://servicodados.ibge.gov.br/api/v3/calendario/`
- **Auth**: none — public API
- **Coverage**: Release calendar of IBGE indicators
- **Delay**: scheduled — published ahead of the release (basis: docs)
- **Revisions**: dates can be rescheduled; the client re-reads the calendar
- **Automatic fallback**: none — none
- **Manual alternatives**: none
- **Cache**: 12h `econcal.py:TTL` (ttl)
- **Rate limits**: none documented
- **Storage / export / ASK**: sqlite_cache / allowed / public — dados públicos
- **Declared exceptions**: none
- **Declared gaps**: none
- **Routes checked against ai_exposure**: `^/api/calendar$`
- **Fixtures**: none; older tests: test_econcal.py; gap: covered by test_econcal.py
- **Canary**: `ibge`
- **Unverified**: nothing flagged

## ONS (carga de energia) (`ons`)

- **Kind**: alt; read by the worker, no SOURCES panel row
- **Endpoints**: `https://ons-aws-prod-opendata.s3.amazonaws.com/dataset/carga_energia_di/CARGA_ENERGIA_{year}.csv`
- **Auth**: none — open S3 files
- **Coverage**: Daily electricity load by subsystem
- **Delay**: scheduled — daily files with a lag (not measured) (basis: unverified)
- **Revisions**: current-year file is refetched; past years are cached 30 days
- **Automatic fallback**: none — none
- **Manual alternatives**: none
- **Cache**: 6h `sources/ons.py:TTL_CURRENT` (ttl); 30d `sources/ons.py:TTL_PAST` (ttl)
- **Rate limits**: none documented
- **Storage / export / ASK**: raw_file_cache / allowed / public — dados abertos ONS
- **Declared exceptions**: none
- **Declared gaps**: none
- **Routes checked against ai_exposure**: `^/api/alt/ons$`
- **Fixtures**: none; older tests: test_altdata.py; gap: covered by test_altdata.py
- **Canary**: none — no canary yet
- **Unverified**: delay

## ANP (preços de combustíveis) (`anp`)

- **Kind**: alt; read by the worker, no SOURCES panel row
- **Endpoints**: `https://www.gov.br/anp/pt-br/centrais-de-conteudo/dados-abertos/arquivos/shpc`
- **Auth**: none — open files, no API
- **Coverage**: Retail fuel prices, weekly averages by product and state
- **Delay**: scheduled — weekly survey; last-4-weeks files (basis: docs)
- **Revisions**: current files are refetched daily
- **Automatic fallback**: none — none
- **Manual alternatives**: none
- **Cache**: 1d `sources/anp.py:TTL_RECENT` (ttl); 60d `sources/anp.py:TTL_PAST` (ttl)
- **Rate limits**: none documented
- **Storage / export / ASK**: raw_file_cache / allowed / public — dados abertos ANP
- **Declared exceptions**: none
- **Declared gaps**: none
- **Routes checked against ai_exposure**: `^/api/alt/anp$`
- **Fixtures**: none; older tests: test_altdata.py; gap: covered by test_altdata.py
- **Canary**: none — no canary yet
- **Unverified**: nothing flagged

## Comex Stat (MDIC) (`comexstat`)

- **Kind**: alt; read by the worker, no SOURCES panel row
- **Endpoints**: `https://api-comexstat.mdic.gov.br/general`
- **Auth**: none — open API (POST)
- **Coverage**: Monthly Brazilian exports and imports by product
- **Delay**: scheduled — monthly release (basis: docs)
- **Revisions**: months are revised; refetched every 12 h
- **Automatic fallback**: none — none
- **Manual alternatives**: none
- **Cache**: 12h `sources/comexstat.py:TTL` (ttl)
- **Rate limits**: the host is blocked from this project's CI (comexstat.py docstring)
- **Storage / export / ASK**: sqlite_cache / allowed / public — dados abertos MDIC
- **Declared exceptions**: none
- **Declared gaps**: none
- **Routes checked against ai_exposure**: `^/api/alt/comex$`, `^/api/econ/trade/latest$`
- **Fixtures**: none; older tests: test_altdata.py; gap: response shape taken from docs, not a live sample
- **Canary**: none — host blocked from CI
- **Unverified**: nothing flagged

## NY Fed (ACM and Markets API) (`nyfed`)

- **Kind**: macro; read by the worker, no SOURCES panel row
- **Endpoints**: `https://www.newyorkfed.org/medialibrary/media/research/data_indicators/ACMTermPremium.xls`, `https://markets.newyorkfed.org/api`
- **Auth**: none — public spreadsheet and Markets Data API
- **Coverage**: ACM term premia; overnight reference rates, reverse repo, SOMA and primary dealer statistics
- **Delay**: scheduled — daily and weekly reference data, published by the New York Fed (basis: docs)
- **Revisions**: the model is re-estimated, so history changes; the whole file is replaced
- **Automatic fallback**: none — none
- **Manual alternatives**: none
- **Cache**: 1d `sources/nyfed.py:TTL` (ttl); 1h `sources/nyfed.py:MARKETS_TTL` (ttl)
- **Rate limits**: none documented
- **Storage / export / ASK**: sqlite_and_raw_cache / allowed / public — dados públicos
- **Declared exceptions**: none
- **Declared gaps**: none
- **Routes checked against ai_exposure**: `^/api/termp$`, `^/api/fedm$`
- **Fixtures**: none; older tests: test_nyfed.py, test_ratescredit.py; gap: covered by test_nyfed.py
- **Canary**: `nyfed`
- **Unverified**: nothing flagged

## NEFIN-USP (fatores de risco) (`nefin`)

- **Kind**: macro; read by the worker, no SOURCES panel row
- **Endpoints**: `https://nefin.com.br/nefindata/risk-factors/nefin_factors.csv`
- **Auth**: none — public CSV
- **Coverage**: Brazilian risk factors (market, size, value, momentum, illiquidity…)
- **Delay**: scheduled — updated by NEFIN on its own schedule (basis: unverified)
- **Revisions**: the file is replaced whole
- **Automatic fallback**: none — none
- **Manual alternatives**: none
- **Cache**: 1d `sources/nefin.py:TTL` (ttl)
- **Rate limits**: none documented
- **Storage / export / ASK**: raw_file_cache / allowed / personal — the route is personal because ticker=PORT regresses the ledger
- **Declared exceptions**: none
- **Declared gaps**: none
- **Routes checked against ai_exposure**: `^/api/nefin$`
- **Fixtures**: none; older tests: test_nefin.py; gap: covered by test_nefin.py
- **Canary**: `nefin`
- **Unverified**: delay

## MoF Japan e Bank of England (curvas) (`jgb_boe`)

- **Kind**: macro; read by the worker, no SOURCES panel row
- **Endpoints**: `https://www.mof.go.jp/english/policy/jgbs/reference/interest_rate/jgbcme.csv`, `https://www.bankofengland.co.uk/boeapps/database/_iadb-fromshowcolumns.asp`
- **Auth**: none — public CSV / CSV export
- **Coverage**: JGB yield curve; UK gilt curve
- **Delay**: eod — daily files (basis: unverified)
- **Revisions**: unverified
- **Automatic fallback**: none — none
- **Manual alternatives**: none
- **Cache**: none declared; cached by curves.py / gmm.py
- **Rate limits**: none documented
- **Storage / export / ASK**: sqlite_cache / allowed / public — dados públicos
- **Declared exceptions**: none
- **Declared gaps**: none
- **Routes checked against ai_exposure**: `^/api/curve/([A-Za-z]{2})$`
- **Fixtures**: none; older tests: test_curves.py; gap: covered by test_curves.py
- **Canary**: `jgb_boe`
- **Unverified**: delay, revision

## Tesouro Transparente (Tesouro Direto) (`tesouro_transparente`)

- **Kind**: market_data; read by the worker, no SOURCES panel row
- **Endpoints**: `https://www.tesourotransparente.gov.br/ckan/dataset/`
- **Auth**: none — open CKAD files
- **Coverage**: Tesouro Direto bond rates and prices, history
- **Delay**: eod — daily file (basis: unverified)
- **Revisions**: the file is replaced whole
- **Automatic fallback**: none — no automatic fallback; TD history can also come from brapi Pro Tesouro
- **Manual alternatives**: `brapi`
- **Cache**: 12h `sources/tesouro_transparente.py:TTL` (ttl); 12h `tesouro.py:DATA_TTL` (ttl)
- **Rate limits**: none documented
- **Storage / export / ASK**: raw_file_cache / allowed / public — dados abertos
- **Declared exceptions**: none
- **Declared gaps**: none
- **Routes checked against ai_exposure**: `^/api/td/history$`, `^/api/tesouro$`
- **Fixtures**: none; older tests: test_tesouro.py, test_altdata.py; gap: covered by test_tesouro.py
- **Canary**: `tesouro_transparente`
- **Unverified**: delay

## CIX (índices personalizados) (`cix`)

- **Kind**: internal; read by the worker, no SOURCES panel row
- **Endpoints**: none (local)
- **Auth**: none — computed locally from the members' own prices
- **Coverage**: Saved custom indices (CIX:<NAME>)
- **Delay**: static — as fresh as the members' prices (basis: code)
- **Revisions**: recomputed from the saved definition
- **Automatic fallback**: none — none
- **Manual alternatives**: none
- **Cache**: none declared; levels cached 6 h per definition version (customindex.py)
- **Rate limits**: none documented
- **Storage / export / ASK**: sqlite_cache / not_applicable / personal — the user's own definition: personal for ASK
- **Declared exceptions**: none
- **Declared gaps**: none
- **Routes checked against ai_exposure**: `^/api/cix/saved$`
- **Fixtures**: none; older tests: test_plan_cix.py; gap: no network
- **Canary**: none — no network
- **Unverified**: nothing flagged

## B3 sistemaswebb3 e arquivos (composições, fluxo, liquidez) (`b3_listed`)

- **Kind**: market_data; read by the worker, no SOURCES panel row
- **Endpoints**: `https://sistemaswebb3-listados.b3.com.br`, `https://arquivos.b3.com.br`
- **Auth**: none — public B3 pages / JSON
- **Coverage**: Index compositions, foreign flow, liquidity tables
- **Delay**: eod — end of day (basis: unverified)
- **Revisions**: unverified
- **Automatic fallback**: none — none
- **Manual alternatives**: none
- **Cache**: 6h `flow.py:RECENT_TTL` (ttl); 60d `flow.py:PAST_TTL` (ttl); 6h `liquidity.py:MARKET_TTL` (ttl)
- **Rate limits**: none documented
- **Storage / export / ASK**: sqlite_cache / personal_use / public — dados públicos B3; uso pessoal
- **Declared exceptions**: none
- **Declared gaps**: none
- **Routes checked against ai_exposure**: `^/api/members$`, `^/api/flow$`
- **Fixtures**: none; older tests: test_members.py, test_liquidity_flow.py; gap: covered by the existing tests
- **Canary**: none — no canary yet
- **Unverified**: delay, revision, rate

## IBGE SIDRA (`ibge_sidra`)

- **Kind**: macro; read by the worker, no SOURCES panel row
- **Endpoints**: `https://apisidra.ibge.gov.br/values/t/1737/n1/all/v/2266/p/all`
- **Auth**: none — open API
- **Coverage**: IPCA index (table 1737) for break-even inflation and VNA
- **Delay**: scheduled — IBGE release calendar (basis: docs)
- **Revisions**: IPCA is not revised
- **Automatic fallback**: none — no automatic fallback; SGS carries IPCA too
- **Manual alternatives**: `bcb`
- **Cache**: none declared; unverified
- **Rate limits**: none documented
- **Storage / export / ASK**: sqlite_cache / allowed / public — dados públicos
- **Declared exceptions**: none
- **Declared gaps**: none
- **Routes checked against ai_exposure**: `^/api/infl$`
- **Fixtures**: none; older tests: test_cycles_inflation.py; gap: covered by test_cycles_inflation.py
- **Canary**: `ibge_sidra`
- **Unverified**: cache

## IPEADATA e IMF (ECON) (`ipea_imf`)

- **Kind**: macro; read by the worker, no SOURCES panel row
- **Endpoints**: `http://www.ipeadata.gov.br`, `https://www.imf.org`
- **Auth**: none — open APIs
- **Coverage**: IPEA series including discontinued EMBI+ Brazil, and IMF WEO projections for ECON and SERIES
- **Delay**: scheduled — IMF WEO twice a year (basis: docs)
- **Revisions**: WEO is re-issued; projections dated in the future are noted, not used as asof (contracts.md)
- **Automatic fallback**: none — none
- **Manual alternatives**: none
- **Cache**: none declared; unverified
- **Rate limits**: none documented
- **Storage / export / ASK**: sqlite_cache / allowed / public — dados abertos; cite the source
- **Declared exceptions**: none
- **Declared gaps**: none
- **Routes checked against ai_exposure**: `^/api/econ$`
- **Fixtures**: none; older tests: test_ecst.py, test_ratescredit.py; gap: covered by test_ecst.py
- **Canary**: none — no canary yet
- **Unverified**: cache, rate

## SEC full-text search e feeds (M&A, alertas, eventos) (`sec_search`)

- **Kind**: filings; read by the worker, no SOURCES panel row
- **Endpoints**: `https://efts.sec.gov`, `https://www.sec.gov`
- **Auth**: none — same SEC User-Agent as the EDGAR entry (shares its pacing row: net source 'SEC EDGAR')
- **Coverage**: 8-K / merger filings full-text search for MNA, EVTS and the alert scanner
- **Delay**: realtime — as filings are accepted (basis: docs)
- **Revisions**: amendments (8-K/A) are separate filings
- **Automatic fallback**: none — none
- **Manual alternatives**: none
- **Cache**: none declared; unverified
- **Rate limits**: 10 requests/second shared with the EDGAR entry (SEC fair access)
- **Storage / export / ASK**: sqlite_cache / allowed / public — domínio público
- **Declared exceptions**: none
- **Declared gaps**: none
- **Routes checked against ai_exposure**: `^/api/mna$`
- **Fixtures**: none; older tests: test_events.py; gap: covered by the existing tests
- **Canary**: none — no canary yet
- **Unverified**: cache

## KRNS (logística, notícias, tendências) (`krns_misc`)

- **Kind**: news; read by the worker, no SOURCES panel row
- **Endpoints**: `https://news.google.com`, `https://www.bing.com`, `https://portwatch.imf.org`, `https://services9.arcgis.com`
- **Auth**: none — public pages / feeds / ArcGIS services
- **Coverage**: Port and chokepoint logistics (IMF PortWatch), news and trend feeds for the KRNS screens
- **Delay**: unverified — unverified (basis: unverified)
- **Revisions**: unverified
- **Automatic fallback**: none — none
- **Manual alternatives**: none
- **Cache**: none declared; unverified
- **Rate limits**: unverified
- **Storage / export / ASK**: sqlite_cache / personal_use / public — pages of third parties scraped for personal use (unverified terms)
- **Declared exceptions**: none
- **Declared gaps**: none
- **Routes checked against ai_exposure**: `^/api/krns/news$`, `^/api/krns/logistics$`
- **Fixtures**: none; gap: not read for this inventory
- **Canary**: none — not read for this inventory
- **Unverified**: coverage, delay, revision, cache, rate, policy

## Our World in Data (grapher) (`owid`)

- **Kind**: alt; read by the worker, no SOURCES panel row
- **Endpoints**: `https://ourworldindata.org/grapher/`
- **Auth**: none — public CSV and metadata files
- **Coverage**: Annual energy, electricity, emissions, electric-car and mineral series by country (owid.CHARTS); OWID processes the original publishers' figures
- **Delay**: scheduled — annual, updated when the original publisher updates (basis: unverified)
- **Revisions**: a refetch overwrites the whole chart (7 days)
- **Automatic fallback**: none — stale copy of the file
- **Manual alternatives**: none
- **Cache**: 7d `sources/owid.py:TTL` (ttl); 30d `sources/owid.py:META_TTL` (ttl)
- **Rate limits**: none documented
- **Storage / export / ASK**: raw_file_cache / allowed / public — CC BY 4.0: cite Our World in Data and the original source
- **Declared exceptions**: none
- **Declared gaps**: none
- **Routes checked against ai_exposure**: `^/api/bnef/series$`, `^/api/bnef/data$`
- **Fixtures**: none; older tests: test_bnef.py; gap: covered by test_bnef.py
- **Canary**: `owid`
- **Unverified**: delay

## Ember (monthly generation, European prices) (`ember`)

- **Kind**: alt; read by the worker, no SOURCES panel row
- **Endpoints**: `https://files.ember-energy.org/public-downloads/generation/outputs/release_generation_monthly_global.csv`, `https://storage.googleapis.com/emb-prod-bkt-publicdata/public-downloads/price/outputs/european_wholesale_electricity_price_data_monthly.csv`
- **Auth**: none — public CSV files; the Ember API (key) is not used
- **Coverage**: Monthly electricity generation by source of about 35 areas and monthly European wholesale prices
- **Delay**: scheduled — monthly (basis: unverified)
- **Revisions**: a refetch overwrites the reduced table
- **Automatic fallback**: none — stale copy
- **Manual alternatives**: none
- **Cache**: 15d `sources/ember.py:TTL_GENERATION` (ttl); 2d `sources/ember.py:TTL_PRICES` (ttl)
- **Rate limits**: none documented
- **Storage / export / ASK**: sqlite_cache / allowed / public — CC BY 4.0
- **Declared exceptions**: none
- **Declared gaps**: none
- **Routes checked against ai_exposure**: `^/api/bnef/series$`
- **Fixtures**: none; older tests: test_bnef.py; gap: covered by test_bnef.py
- **Canary**: none — no canary yet
- **Unverified**: delay

## CCEE (PLD horário) (`ccee`)

- **Kind**: alt; read by the worker, no SOURCES panel row
- **Endpoints**: `https://dadosabertos.ccee.org.br/api/3/action/`
- **Auth**: none — open CKAN API
- **Coverage**: Hourly settlement price (PLD) by submarket since 2021; the weekly PLD before 2021 is not read
- **Delay**: scheduled — the 24 hours of a day are published the evening before (basis: unverified)
- **Revisions**: the current month is refetched every 3 h; past months are cached 30 days
- **Automatic fallback**: none — stale copy
- **Manual alternatives**: none
- **Cache**: 1d `sources/ccee.py:TTL_INDEX` (ttl); 3h `sources/ccee.py:TTL_CURRENT` (ttl); 30d `sources/ccee.py:TTL_PAST` (ttl)
- **Rate limits**: none documented
- **Storage / export / ASK**: sqlite_cache / allowed / public — CC BY 4.0
- **Declared exceptions**: none
- **Declared gaps**: none
- **Routes checked against ai_exposure**: `^/api/bnef/grid$`
- **Fixtures**: none; older tests: test_bnef.py; gap: covered by test_bnef.py
- **Canary**: none — no canary yet
- **Unverified**: delay

## ANEEL (SIGA) (`aneel`)

- **Kind**: alt; read by the worker, no SOURCES panel row
- **Endpoints**: `https://dadosabertos.aneel.gov.br/dataset/6d90b77c-c5f5-4d81-bdec-7bc619494bb9/resource/11ec447d-698d-4ab8-977f-b424d5deee6a/download/siga-empreendimentos-geracao.csv`
- **Auth**: none — open file
- **Coverage**: Brazilian generation projects by technology, phase, state and year; no distributed generation
- **Delay**: scheduled — about monthly (basis: unverified)
- **Revisions**: a refetch overwrites the reduced table (7 days)
- **Automatic fallback**: none — stale copy
- **Manual alternatives**: none
- **Cache**: 7d `sources/aneel.py:TTL` (ttl)
- **Rate limits**: none documented
- **Storage / export / ASK**: sqlite_cache / allowed / public — dados abertos ANEEL
- **Declared exceptions**: none
- **Declared gaps**: none
- **Routes checked against ai_exposure**: `^/api/bnef/grid$`
- **Fixtures**: none; older tests: test_bnef.py; gap: covered by test_bnef.py
- **Canary**: none — no canary yet
- **Unverified**: delay

## ONS (reservatórios, CMO, balanço, cortes) (`ons_power`)

- **Kind**: alt; read by the worker, no SOURCES panel row
- **Endpoints**: `https://ons-aws-prod-opendata.s3.amazonaws.com/dataset/`
- **Auth**: none — open S3 files
- **Coverage**: Stored energy, weekly marginal cost, hourly balance by source and wind/solar curtailment by subsystem and state
- **Delay**: scheduled — daily files with a lag of one to two days (basis: unverified)
- **Revisions**: current-year files are refetched every 6 h, past years cached 30 days; curtailment months daily (current), every 5 days (last) or 120 days
- **Automatic fallback**: none — stale copy
- **Manual alternatives**: none
- **Cache**: 6h `sources/ons_power.py:TTL_CURRENT` (ttl); 30d `sources/ons_power.py:TTL_PAST` (ttl)
- **Rate limits**: none documented
- **Storage / export / ASK**: sqlite_and_raw_cache / allowed / public — dados abertos ONS
- **Declared exceptions**: none
- **Declared gaps**: none
- **Routes checked against ai_exposure**: `^/api/bnef/grid$`, `^/api/bnef/series$`
- **Fixtures**: none; older tests: test_bnef.py; gap: covered by test_bnef.py
- **Canary**: none — no canary yet
- **Unverified**: delay

## EIA outlooks (STEO, AEO) (`eia_outlook`)

- **Kind**: alt; read by the worker, no SOURCES panel row
- **Endpoints**: `https://www.eia.gov/outlooks/steo/xls/STEO_m.xlsx`, `https://www.eia.gov/outlooks/aeo/excel/aeotab{n}.xlsx`
- **Auth**: none — public workbooks (the EIA API with a key is the separate entry eia)
- **Coverage**: Short-Term Energy Outlook series (history and forecast) and Annual Energy Outlook tables 8 and 16 (US, one case, to 2050)
- **Delay**: scheduled — STEO monthly, AEO yearly (basis: unverified)
- **Revisions**: a refetch overwrites the parsed table
- **Automatic fallback**: none — stale copy
- **Manual alternatives**: none
- **Cache**: 1d `sources/eia_outlook.py:TTL_STEO` (ttl); 14d `sources/eia_outlook.py:TTL_AEO` (ttl)
- **Rate limits**: none documented
- **Storage / export / ASK**: sqlite_cache / allowed / public — US federal government, public domain
- **Declared exceptions**: none
- **Declared gaps**: none
- **Routes checked against ai_exposure**: `^/api/bnef/neo$`
- **Fixtures**: none; older tests: test_bnef.py; gap: covered by test_bnef.py
- **Canary**: none — no canary yet
- **Unverified**: delay

## BI research feeds and podcasts (`bi_research`)

- **Kind**: news; read by the worker, no SOURCES panel row
- **Endpoints**: `https://www.federalreserve.gov/feeds/press_all.xml`, `https://www.eia.gov/rss/todayinenergy.xml`, `https://about.bnef.com/insights/feed/`, `https://news.google.com/rss/search`
- **Auth**: none — public RSS / Atom / JSON feeds (SEC requests carry the user's SEC_USER_AGENT when it is set)
- **Coverage**: 158 feeds (central banks, agencies, academic series, trade press; registry with licence remarks in sources/research_feeds.py) and 22 podcast shows; title, link, lead <= 300 characters, authors, dates
- **Delay**: realtime — as the publisher posts; polled on each feed's interval (30 min to 12 h) (basis: unverified)
- **Revisions**: items are keyed by canonical link; a corrected title, lead or date of the same feed overwrites the stored one
- **Automatic fallback**: none — a feed that fails is named in meta / BI Settings and its interval doubles (at most 6 h); the others keep working
- **Manual alternatives**: none
- **Cache**: 3h `bi.py:PODCAST_TTL` (podcast episodes); 30min `bi.py:PEERS_TTL` (screener rows of a node); items kept 60 days (news), 400 (papers, analysis), 180 (others): bi_feed.RETENTION_DAYS; conditional GET with ETag / Last-Modified
- **Rate limits**: none documented
- **Storage / export / ASK**: sqlite_cache / personal_use / public — title, link and lead only; each feed's licence remark is in the registry
- **Declared exceptions**: none
- **Declared gaps**: none
- **Routes checked against ai_exposure**: `^/api/bi/home$`, `^/api/bi/research$`, `^/api/bi/podcasts$`
- **Fixtures**: none; older tests: test_bi.py; gap: many dialects; real excerpts in tests/fixtures/bi_feeds.json, not the 4-case shape
- **Canary**: none — 158 feeds: BI Settings (/api/bi/feeds) shows each feed's last poll and error
- **Unverified**: delay, rate

## ICE (páginas públicas de futuros) (`ice_futures`)

- **Kind**: market_data; read by the worker, no SOURCES panel row
- **Endpoints**: `https://www.ice.com/marketdata/api/productguide/charting`
- **Auth**: none — unofficial JSON of ICE's product pages, browser-like headers, no key
- **Coverage**: Month contracts with activity (last, change, volume) and two years of daily settlements: Brent, WTI, gasoil, TTF, EUA, plus the ~130 ICE Futures Energy Division / ICE US products of COMM's CFTC list (power, gas basis and index, NGLs, RECs, carbon, RINs, fuel oil, crude diffs, canola; commquotes.ICE_PRODUCTS); no open interest, no expired contracts
- **Delay**: delayed — delayed prices as ICE labels them; lag not measured (basis: unverified)
- **Revisions**: none: each refresh overwrites
- **Automatic fallback**: none — none automatic; Yahoo has NYMEX Brent and WTI
- **Manual alternatives**: `yahoo`
- **Cache**: 5min `commcurve.py:ICE_TTL` (ttl); 12h `commcurve.py:ICE_HIST_TTL` (ttl); 30min `commquotes.py:TTL` (ttl)
- **Rate limits**: undocumented; about 70 requests in a minute answered HTTP 429 with Retry-After ~45 min; code gaps `ICE` 0.6s
- **Storage / export / ASK**: sqlite_cache / personal_use / public — páginas públicas não oficiais; só uso pessoal
- **Declared exceptions**: none
- **Declared gaps**: none
- **Routes checked against ai_exposure**: `^/api/comm/curve/([A-Za-z0-9.=_\-]+)$`, `^/api/ratefut$`, `^/api/comm/products$`
- **Fixtures**: none; older tests: test_commcurve.py; gap: parsing covered by small real cuts in test_commcurve.py
- **Canary**: `ice_futures`
- **Unverified**: delay

## ENTSOG Transparency Platform (`entsog`)

- **Kind**: alt; read by the worker, no SOURCES panel row
- **Endpoints**: `https://transparency.entsog.eu/api/v1/operationalData.json`
- **Auth**: none — open API
- **Coverage**: European physical gas flows per point, daily (hourly where the operator publishes it); LINE and DSET EUGAS
- **Delay**: scheduled — the gas day after it closes (about D+1), provisional until the operators confirm (basis: docs)
- **Revisions**: provisional values are replaced in place; the newest update of a row wins
- **Automatic fallback**: none — none
- **Manual alternatives**: none
- **Cache**: 30min `gasflows.py:PAGE_TTL` (ttl (page window)); closed years of a history: 30 days (inline)
- **Rate limits**: none documented
- **Storage / export / ASK**: sqlite_cache / allowed / public — uso livre com citação da ENTSOG TP
- **Declared exceptions**: none
- **Declared gaps**: none
- **Routes checked against ai_exposure**: `^/api/line/page/([A-Za-z0-9]{2,12})$`
- **Fixtures**: none; older tests: test_gasflows.py; gap: captured rows in tests/fixtures/flows
- **Canary**: `entsog`
- **Unverified**: nothing flagged

## EIA (bulk e planilhas, sem chave) (`eia_bulk`)

- **Kind**: macro; read by the worker, no SOURCES panel row
- **Endpoints**: `https://www.eia.gov/opendata/bulk/NG.zip`, `https://www.eia.gov/dnav/pet/xls/PET_STOC_WSTK_DCU_NUS_W.xls`
- **Auth**: none — public files
- **Coverage**: US gas trade, LNG by destination and terminal, storage; petroleum movements, stocks and crude trade (LINE, DSET)
- **Delay**: scheduled — weekly and monthly EIA releases (basis: docs)
- **Revisions**: EIA revises months in place; DSET's Audit tab records the revisions seen
- **Automatic fallback**: none — the same series exist in the keyed API (manual)
- **Manual alternatives**: `eia`
- **Cache**: 12h `sources/eia_bulk.py:TTL` (ttl)
- **Rate limits**: none documented
- **Storage / export / ASK**: sqlite_and_raw_cache / allowed / public — domínio público (governo dos EUA)
- **Declared exceptions**: none
- **Declared gaps**: none
- **Routes checked against ai_exposure**: `^/api/dset/([A-Za-z0-9]{2,12})$`
- **Fixtures**: none; older tests: test_gasflows.py, test_datasets.py; gap: captured lines in tests/fixtures/flows
- **Canary**: none — no canary yet
- **Unverified**: nothing flagged

## UN Comtrade (prévia pública) (`comtrade`)

- **Kind**: alt; read by the worker, no SOURCES panel row
- **Endpoints**: `https://comtradeapi.un.org/public/v1/preview/C`
- **Auth**: none — keyless preview API
- **Coverage**: Annual customs imports by reporter and partner, one HS heading (LINE, DSET COMTR)
- **Delay**: scheduled — annual returns, months after the year closes (basis: docs)
- **Revisions**: returns are revised in place; refetched every 7 days
- **Automatic fallback**: none — none; an answer truncated at 500 rows is refused
- **Manual alternatives**: none
- **Cache**: 7d `sources/comtrade.py:TTL` (ttl)
- **Rate limits**: answers 429 above about one call every 2 s; code gaps `UN Comtrade` 2.0s
- **Storage / export / ASK**: sqlite_cache / allowed / public — uso com citação (UN Comtrade)
- **Declared exceptions**: none
- **Declared gaps**: none
- **Routes checked against ai_exposure**: `^/api/line/page/([A-Za-z0-9]{2,12})$`
- **Fixtures**: none; older tests: test_gasflows.py; gap: captured rows in tests/fixtures/flows
- **Canary**: `comtrade`
- **Unverified**: nothing flagged

## Comex Stat por país (`comexdest`)

- **Kind**: alt; read by the worker, no SOURCES panel row
- **Endpoints**: `https://api-comexstat.mdic.gov.br/general`
- **Auth**: none — open API (POST)
- **Coverage**: Monthly Brazilian exports and imports of one HS4 heading by partner country (LINE BRAG, DSET COMEX)
- **Delay**: scheduled — monthly release; the running month is partial (basis: docs)
- **Revisions**: months are revised; refetched every 12 h
- **Automatic fallback**: none — none
- **Manual alternatives**: none
- **Cache**: 12h `sources/comexdest.py:TTL` (ttl)
- **Rate limits**: none documented
- **Storage / export / ASK**: sqlite_cache / allowed / public — dados abertos MDIC
- **Declared exceptions**: none
- **Declared gaps**: none
- **Routes checked against ai_exposure**: `^/api/dset/([A-Za-z0-9]{2,12})$`
- **Fixtures**: none; older tests: test_gasflows.py; gap: captured rows in tests/fixtures/flows
- **Canary**: none — no canary yet
- **Unverified**: nothing flagged

## energy-charts.info e Elexon (`energycharts`)

- **Kind**: alt; read by the worker, no SOURCES panel row
- **Endpoints**: `https://api.energy-charts.info/cbpf`, `https://data.elexon.co.uk/bmrs/api/v1/generation/outturn/interconnectors`
- **Auth**: none — open APIs
- **Coverage**: European cross-border power flows and day-ahead prices; GB interconnectors (LINE, DSET EUPOW)
- **Delay**: delayed — quarter-hours and half-hours published through the day; LINE uses complete days (basis: docs)
- **Revisions**: the running day is completed in place
- **Automatic fallback**: none — none; a country that answers 429 is listed as missing
- **Manual alternatives**: none
- **Cache**: 30min `sources/energycharts.py:TTL` (ttl)
- **Rate limits**: answers 429 to bursts; code gaps `energy-charts.info` 2.0s
- **Storage / export / ASK**: sqlite_cache / allowed / public — CC BY 4.0 (energy-charts); licença BMRS (Elexon)
- **Declared exceptions**: none
- **Declared gaps**: none
- **Routes checked against ai_exposure**: `^/api/line/page/([A-Za-z0-9]{2,12})$`
- **Fixtures**: none; older tests: test_gasflows.py; gap: captured rows in tests/fixtures/flows
- **Canary**: `energycharts`
- **Unverified**: nothing flagged

## Eurostat (gás) (`estatgas`)

- **Kind**: macro; read by the worker, no SOURCES panel row
- **Endpoints**: `https://ec.europa.eu/eurostat/api/dissemination/statistics/1.0/data`
- **Auth**: none — open API
- **Coverage**: Monthly gas stocks (nrg_stk_gasm) and gas imports by partner (nrg_ti_gasm)
- **Delay**: scheduled — 1 to 3 months after the month, by country (basis: docs)
- **Revisions**: datasets are revised in place
- **Automatic fallback**: none — none
- **Manual alternatives**: none
- **Cache**: 12h `sources/estatgas.py:TTL` (ttl)
- **Rate limits**: none documented
- **Storage / export / ASK**: sqlite_cache / allowed / public — reutilização com citação (Decisão 2011/833/UE)
- **Declared exceptions**: none
- **Declared gaps**: none
- **Routes checked against ai_exposure**: `^/api/dset/([A-Za-z0-9]{2,12})$`
- **Fixtures**: none; older tests: test_gasflows.py; gap: JSON-stat sample inside test_gasflows.py
- **Canary**: `estatgas`
- **Unverified**: nothing flagged

## JODI (`jodi`)

- **Kind**: macro; read by the worker, no SOURCES panel row
- **Endpoints**: `https://www.jodidata.org/_resources/files/downloads`
- **Auth**: none — public files
- **Coverage**: World oil (monthly, by country) and gas; the public gas file stopped at April 2025
- **Delay**: scheduled — about 2 months (basis: docs)
- **Revisions**: files are replaced whole
- **Automatic fallback**: none — none
- **Manual alternatives**: none
- **Cache**: 1d `sources/jodi.py:TTL_NOW` (ttl)
- **Rate limits**: none documented
- **Storage / export / ASK**: sqlite_and_raw_cache / allowed / public — livre com citação (JODI)
- **Declared exceptions**: none
- **Declared gaps**: none
- **Routes checked against ai_exposure**: `^/api/dset/([A-Za-z0-9]{2,12})$`
- **Fixtures**: none; older tests: test_datasets.py; gap: captured rows in tests/fixtures/flows
- **Canary**: none — no canary yet
- **Unverified**: nothing flagged

## USDA FAS PSD (`usda_psd`)

- **Kind**: macro; read by the worker, no SOURCES panel row
- **Endpoints**: `https://apps.fas.usda.gov/psdonline/downloads`
- **Auth**: none — public files
- **Coverage**: World grain and oilseed supply and demand by country and marketing year
- **Delay**: scheduled — monthly, with WASDE (basis: docs)
- **Revisions**: files are replaced whole; the current and next years are USDA estimates
- **Automatic fallback**: none — none
- **Manual alternatives**: none
- **Cache**: 3d `sources/usda_psd.py:TTL` (ttl)
- **Rate limits**: none documented
- **Storage / export / ASK**: sqlite_and_raw_cache / allowed / public — domínio público (governo dos EUA)
- **Declared exceptions**: none
- **Declared gaps**: none
- **Routes checked against ai_exposure**: `^/api/dset/([A-Za-z0-9]{2,12})$`
- **Fixtures**: none; older tests: test_datasets.py; gap: captured rows in tests/fixtures/flows
- **Canary**: none — no canary yet
- **Unverified**: nothing flagged

## Banco Mundial (Pink Sheet) (`wbpink`)

- **Kind**: macro; read by the worker, no SOURCES panel row
- **Endpoints**: `https://www.worldbank.org/en/research/commodity-markets`
- **Auth**: none — public spreadsheet
- **Coverage**: About 70 monthly commodity prices (DSET PINK)
- **Delay**: scheduled — first days of the next month (basis: docs)
- **Revisions**: the file is replaced whole
- **Automatic fallback**: none — none
- **Manual alternatives**: none
- **Cache**: 1d `sources/wbpink.py:TTL` (ttl)
- **Rate limits**: none documented
- **Storage / export / ASK**: sqlite_and_raw_cache / allowed / public — CC BY 4.0
- **Declared exceptions**: none
- **Declared gaps**: none
- **Routes checked against ai_exposure**: `^/api/dset/([A-Za-z0-9]{2,12})$`
- **Fixtures**: none; older tests: test_datasets.py; gap: workbook built inside test_datasets.py
- **Canary**: none — no canary yet
- **Unverified**: nothing flagged

## Damodaran Online (NYU Stern) (`damodaran`)

- **Kind**: macro; read by the worker, no SOURCES panel row
- **Endpoints**: `https://pages.stern.nyu.edu/~adamodar/pc/datasets/ctryprem.xlsx`
- **Auth**: none — public spreadsheet
- **Coverage**: sovereign 10-year CDS spreads and Moody's ratings of ~80 countries (about as many are NA) at the file's snapshot date: the CDS strip under GMM
- **Delay**: scheduled — annual snapshot (January, sometimes a July update); the sheet's header names the date (basis: code)
- **Revisions**: the file is replaced whole; no history kept
- **Automatic fallback**: none — none: the strip says the CDS levels are unavailable; the board is unaffected
- **Manual alternatives**: none
- **Cache**: 7d `sources/damodaran.py:TTL` (ttl); net.cached_file; a stale copy is used when the refresh fails
- **Rate limits**: none documented
- **Storage / export / ASK**: raw_file_cache / personal_use / public — dados públicos de Aswath Damodaran (NYU Stern) — uso pessoal, citar a fonte
- **Declared exceptions**: none
- **Declared gaps**: none
- **Routes checked against ai_exposure**: `^/api/gmm$`
- **Fixtures**: none; older tests: test_gmm.py; gap: cells shaped like the real sheet inside test_gmm.py
- **Canary**: `damodaran`
- **Unverified**: nothing flagged

## FMI (WEO DataMapper) (`imfweo`)

- **Kind**: macro; read by the worker, no SOURCES panel row
- **Endpoints**: `https://www.imf.org/external/datamapper/api/v1`
- **Auth**: none — open API
- **Coverage**: World Economic Outlook indicators by country and year, projections included and labelled
- **Delay**: scheduled — April and October editions (basis: docs)
- **Revisions**: each edition replaces the whole history
- **Automatic fallback**: none — none
- **Manual alternatives**: none
- **Cache**: 7d `sources/imfweo.py:TTL` (ttl)
- **Rate limits**: none documented
- **Storage / export / ASK**: sqlite_cache / allowed / public — uso com citação (FMI)
- **Declared exceptions**: none
- **Declared gaps**: none
- **Routes checked against ai_exposure**: `^/api/dset/([A-Za-z0-9]{2,12})$`
- **Fixtures**: none; older tests: test_datasets.py; gap: sample inside test_datasets.py
- **Canary**: `imfweo`
- **Unverified**: nothing flagged

## EEX (leilões de EUA) (`eexeua`)

- **Kind**: alt; read by the worker, no SOURCES panel row
- **Endpoints**: `https://public.eex-group.com/eex/eua-auction-report/`
- **Auth**: none — public report
- **Coverage**: EU ETS primary auctions: price, volume and bids (DSET CARBON)
- **Delay**: eod — on the auction day (basis: docs)
- **Revisions**: rows are appended; cancelled auctions have no price
- **Automatic fallback**: none — none
- **Manual alternatives**: none
- **Cache**: 6h `sources/eexeua.py:TTL` (ttl)
- **Rate limits**: none documented
- **Storage / export / ASK**: sqlite_and_raw_cache / personal_use / public — relatório público da EEX, uso pessoal
- **Declared exceptions**: none
- **Declared gaps**: none
- **Routes checked against ai_exposure**: `^/api/dset/([A-Za-z0-9]{2,12})$`
- **Fixtures**: none; older tests: test_datasets.py; gap: workbook built inside test_datasets.py
- **Canary**: none — no canary yet
- **Unverified**: nothing flagged

## NY Fed (GSCPI) (`gscpi`)

- **Kind**: macro; read by the worker, no SOURCES panel row
- **Endpoints**: `https://www.newyorkfed.org/medialibrary/research/interactives/gscpi/downloads/gscpi_data.xlsx`
- **Auth**: none — public spreadsheet
- **Coverage**: Global Supply Chain Pressure Index, monthly
- **Delay**: scheduled — first days of the next month (basis: docs)
- **Revisions**: re-estimated every month: the whole history changes
- **Automatic fallback**: none — none
- **Manual alternatives**: none
- **Cache**: 1d `sources/gscpi.py:TTL` (ttl)
- **Rate limits**: none documented
- **Storage / export / ASK**: sqlite_and_raw_cache / allowed / public — uso com citação (NY Fed)
- **Declared exceptions**: none
- **Declared gaps**: none
- **Routes checked against ai_exposure**: `^/api/dset/([A-Za-z0-9]{2,12})$`
- **Fixtures**: none; older tests: test_datasets.py; gap: sample inside test_datasets.py
- **Canary**: `gscpi`
- **Unverified**: nothing flagged

## Cotações de câmbio ao vivo e fixings (`fxfeeds`)

- **Kind**: market_data; read by the worker, no SOURCES panel row
- **Endpoints**: `https://scanner.tradingview.com/forex/scan`, `https://forex-data-feed.swissquote.com/public-quotes/bboquotes/instrument/`, `https://api.kraken.com/0/public/Ticker`, `https://api.nbp.pl/api/exchangerates/tables/c/`, `https://fred.stlouisfed.org/graph/fredgraph.csv`, `https://api.fiscaldata.treasury.gov/services/api/fiscal_service/v1/accounting/od/rates_of_exchange`
- **Auth**: none — keyless
- **Coverage**: broker bid/ask by feed, Swissquote spread profiles, Kraken FX books, NBP table C, Fed H.10, US Treasury reporting rates
- **Delay**: realtime — broker feeds carry no quote time: the time shown is the read (basis: code)
- **Revisions**: none
- **Automatic fallback**: none — a source that fails is left out and named
- **Manual alternatives**: none
- **Cache**: none declared; live answer shared 8 s in memory; fixings in kv (fxquotes.py)
- **Rate limits**: none documented
- **Storage / export / ASK**: sqlite_cache / personal_use / public — TradingView/Swissquote: personal use, never redistributed
- **Declared exceptions**: none
- **Declared gaps**: none
- **Routes checked against ai_exposure**: `^/api/fx/quotes/([A-Za-z]{6})$`
- **Fixtures**: none; older tests: test_fx_screens.py; gap: covered by test_fx_screens.py
- **Canary**: `fxfeeds`
- **Unverified**: nothing flagged

## Pesquisas e projeções de câmbio (BCE, BCRA, OCDE, FMI) (`fxsurveys`)

- **Kind**: macro; read by the worker, no SOURCES panel row
- **Endpoints**: `https://www.ecb.europa.eu/stats/prices/indic/forecast/shared/files/SPF_individual_forecasts.zip`, `https://data-api.ecb.europa.eu/service/data/MPD/`, `https://www.bcra.gob.ar/archivos/Pdfs/PublicacionesEstadisticas/informes/relevamiento-expectativas-mercado-historico.xlsx`, `https://sdmx.oecd.org/public/rest/data/OECD.ECO.MAD`, `https://api.imf.org/external/sdmx/2.1/data/IMF.RES`
- **Auth**: none — keyless
- **Coverage**: SPF answers (EURUSD), ECB staff assumptions, BCRA REM (USDARS), OECD EO EXCHUD, IMF WEO NGDP/NGDPD/PPPEX, IMF IL reserves
- **Delay**: scheduled — quarterly / monthly releases (basis: code)
- **Revisions**: OECD and WEO replace the edition: each release is kept in kv (fxfc:vint)
- **Automatic fallback**: none — a source that fails is named in errors
- **Manual alternatives**: none
- **Cache**: none declared; 1-3 days in kv (fxfc.py)
- **Rate limits**: none documented
- **Storage / export / ASK**: sqlite_cache / allowed / public — dados públicos
- **Declared exceptions**: none
- **Declared gaps**: none
- **Routes checked against ai_exposure**: `^/api/fxfc$`
- **Fixtures**: none; older tests: test_fx_screens.py; gap: covered by test_fx_screens.py
- **Canary**: none — no canary yet
- **Unverified**: nothing flagged

## Opções de ETFs (Cboe → Yahoo → Nasdaq) (`etf_options`)

- **Kind**: market_data; read by the worker, no SOURCES panel row
- **Endpoints**: `https://api.nasdaq.com/api/quote/`, `https://query2.finance.yahoo.com/v7/finance/options/`
- **Auth**: none — keyless (Yahoo anonymous cookie + crumb)
- **Coverage**: whole chain of one ETF (FXE, FXY, GLD…): strike, side, bid, ask, open interest
- **Delay**: delayed — about 15 minutes (basis: docs)
- **Revisions**: none
- **Automatic fallback**: none — inside the module: Cboe, else Yahoo, else Nasdaq
- **Manual alternatives**: none
- **Cache**: 15min `sources/etf_options.py:TTL` (ttl)
- **Rate limits**: none documented
- **Storage / export / ASK**: sqlite_cache / personal_use / public — personal use
- **Declared exceptions**: none
- **Declared gaps**: none
- **Routes checked against ai_exposure**: `^/api/fxvol/([A-Za-z]{6})$`
- **Fixtures**: none; older tests: test_fx_screens.py; gap: covered by test_fx_screens.py
- **Canary**: `etf_options`
- **Unverified**: delay

## Ratings soberanos (Wikipedia, countryeconomy.com) (`sovereign_ratings`)

- **Kind**: alt; read by the worker, no SOURCES panel row
- **Endpoints**: `https://en.wikipedia.org/w/api.php`, `https://countryeconomy.com/ratings/`
- **Auth**: none — keyless
- **Coverage**: S&P, Fitch and Moody's long-term ratings, outlook and action date; history per country
- **Delay**: irregular — volunteer-edited (basis: code)
- **Revisions**: replaced
- **Automatic fallback**: none — per agency the newer of the two is shown and named
- **Manual alternatives**: none
- **Cache**: none declared; 1 day / 3 days in kv (fxratings.py)
- **Rate limits**: none documented
- **Storage / export / ASK**: sqlite_cache / personal_use / public — CC BY-SA / personal use
- **Declared exceptions**: none
- **Declared gaps**: none
- **Routes checked against ai_exposure**: `^/api/sovereign/ratings$`
- **Fixtures**: none; older tests: test_fx_screens.py; gap: covered by test_fx_screens.py
- **Canary**: `sovereign_ratings`
- **Unverified**: nothing flagged

## DTCC SDR (divulgação pública CFTC/SEC) (`dtcc_sdr`)

- **Kind**: market_data; read by the worker, no SOURCES panel row
- **Endpoints**: `https://kgc0418-tdw-data-0.s3.amazonaws.com/cftc/eod/CFTC_CUMULATIVE_RATES_2026_11_24.zip`
- **Auth**: none — public bucket, no key
- **Coverage**: OTC derivative trades publicly disseminated in the US: credit, rates and FX (end-of-day files and intraday slices); large sizes are capped; deliverable FX forwards are exempt
- **Delay**: eod — end-of-day files appear about 00:15 UTC of the next day; intraday slices through the day (basis: code)
- **Revisions**: corrections and cancellations inside a session's file are applied; those disseminated on later days are not
- **Automatic fallback**: none — none: DTCC is the only publisher of these files used here
- **Manual alternatives**: none
- **Cache**: 400d `sources/sdr_fx.py:KEEP_TTL` (ttl); 2h `sources/sdr_fx.py:MISS_TTL` (ttl); 30d `sources/sdr_energy.py:TTL` (ttl)
- **Rate limits**: none documented; code gaps `DTCC SDR` 0.08s
- **Storage / export / ASK**: sqlite_cache / allowed / public — public dissemination required by CFTC part 43 / SEC Regulation SBSR
- **Declared exceptions**: none
- **Declared gaps**: none
- **Routes checked against ai_exposure**: `^/api/sdr/volumes$`, `^/api/swpc$`, `^/api/swpc/curve$`, `^/api/swpc/history$`, `^/api/swpc/inflation$`, `^/api/swpc/vol$`, `^/api/swpc/policy$`, `^/api/fwcm$`, `^/api/fwcm/surface$`, `^/api/fwcm/compare$`, `^/api/ilbe$`, `^/api/dlib/price$`, `^/api/ratefut/hedge$`, `^/api/rfr/term$`, `^/api/rfr/em$`, `^/api/rfr/mm$`, `^/api/nrgb/otc$`
- **Fixtures**: none; older tests: test_sdr.py; gap: covered by test_sdr.py
- **Canary**: none — no canary yet
- **Unverified**: nothing flagged

## OFAC Sanctions List Service (`ofac`)

- **Kind**: alt; read by the worker, no SOURCES panel row
- **Endpoints**: `https://sanctionslistservice.ofac.treas.gov/api/publicationpreview/exports/`
- **Auth**: none — public US Treasury files
- **Coverage**: SDN and Consolidated (non-SDN) entities with a.k.a. names (W Sanctions column); individuals, vessels and aircraft dropped; exact normalised-name match only
- **Delay**: scheduled — files republished by OFAC on each designation (basis: unverified)
- **Revisions**: whole files replaced; no history kept
- **Automatic fallback**: none — none: the Sanctions column says the list is unavailable
- **Manual alternatives**: none
- **Cache**: 1d `sources/ofac.py:TTL` (ttl); net.cached_file, parsed index memoised per file version
- **Rate limits**: none documented
- **Storage / export / ASK**: raw_file_cache / allowed / public — domínio público (governo dos EUA)
- **Declared exceptions**: none
- **Declared gaps**: none
- **Routes checked against ai_exposure**: `^/api/w/sanctions$`
- **Fixtures**: none; older tests: test_wsboards.py; gap: lines copied from the real files inside test_wsboards.py
- **Canary**: `ofac`
- **Unverified**: delay

## iShares Canada (carteiras de ETF) (`ishares_ca`)

- **Kind**: alt; read by the worker, no SOURCES panel row
- **Endpoints**: `https://www.blackrock.com/ca/investors/en/products/239837/ishares-sptsx-capped-composite-index-etf/1464253357814.ajax`
- **Auth**: none — public holdings CSV of the fund page
- **Coverage**: daily holdings of iShares XIC: the S&P/TSX Composite member list behind WEI's advancers/decliners (prices come from the TradingView scanner)
- **Delay**: eod — holdings dated the previous business day (basis: code)
- **Revisions**: whole file replaced each day; no history kept
- **Automatic fallback**: none — none: WEI shows S&P/TSX Adv/Dcl as unavailable
- **Manual alternatives**: none
- **Cache**: 1d `sources/ishares_ca.py:TTL` (ttl); net.cached_file; a stale copy is used when the refresh fails
- **Rate limits**: none documented
- **Storage / export / ASK**: raw_file_cache / personal_use / public — arquivo público do site da BlackRock — uso pessoal
- **Declared exceptions**: none
- **Declared gaps**: none
- **Routes checked against ai_exposure**: `^/api/wei/breadth$`
- **Fixtures**: none; older tests: test_wsboards.py; gap: trimmed copy of the real file inside test_wsboards.py
- **Canary**: `ishares_ca`
- **Unverified**: nothing flagged

## Bid / ask do cabeçalho (Coinbase, AwesomeAPI, Hyperliquid) (`bidask`)

- **Kind**: market_data; read by the worker, no SOURCES panel row
- **Endpoints**: `https://api.exchange.coinbase.com/products/`, `https://economia.awesomeapi.com.br/last/`
- **Auth**: none — public keyless endpoints; perpetuals reuse the Hyperliquid book of the hyperliquid entry (orderbook.py)
- **Coverage**: best bid / ask of crypto (Coinbase Exchange), perpetuals (Hyperliquid top of book) and currency pairs (AwesomeAPI contributors); US stocks go to the alpaca entry; B3 and the other stocks are refused, nothing is estimated
- **Delay**: realtime — 15 s memo in memory (basis: code)
- **Revisions**: none: each read overwrites
- **Automatic fallback**: none — none: an unsupported or failing id answers an error and the header keeps '—'
- **Manual alternatives**: none
- **Cache**: 15s `bidask.py:MEMO_S` (ttl (memory))
- **Rate limits**: none documented
- **Storage / export / ASK**: memory_only / personal_use / public — endpoints públicos; só uso pessoal
- **Declared exceptions**: none
- **Declared gaps**: none
- **Routes checked against ai_exposure**: `^/api/bidask/([A-Za-z0-9._\-=^]{1,40})$`
- **Fixtures**: none; older tests: test_bidask.py; gap: captured answers in tests/fixtures/bidask
- **Canary**: `bidask`
- **Unverified**: nothing flagged

## Imprensa internacional e opinião (RSS: TOP / FIRS) (`world_news`)

- **Kind**: news; read by the worker, no SOURCES panel row
- **Endpoints**: `https://www.cnbc.com/id/100003114/device/rss/rss.html`, `https://feeds.content.dowjones.io/public/rss/mw_topstories`, `https://www.ft.com/markets?format=rss`, `https://feeds.bbci.co.uk/news/business/rss.xml`, `https://www.theguardian.com/uk/business/rss`, `https://rss.nytimes.com/services/xml/rss/nyt/Economy.xml`, `https://www.coindesk.com/arc/outboundfeeds/rss/`, `https://cointelegraph.com/rss`, `https://www.project-syndicate.org/rss`, `https://feeds.finance.yahoo.com/rss/2.0/headline`
- **Auth**: none — public RSS; the SEC 8-K desk uses the SEC_USER_AGENT of the edgar entry
- **Coverage**: title, link and lead only (newspages.WORLD_FEEDS lists all 29 feeds); Yahoo per-symbol headlines for FIRS / CN without a Finnhub key
- **Delay**: realtime — as the publisher posts; polled every 6 to 60 min per feed (basis: code)
- **Revisions**: items keyed by canonical link; a refetch overwrites title and lead
- **Automatic fallback**: none — a failing feed is named in the Sources dialog; the others keep working
- **Manual alternatives**: none
- **Cache**: 1d `newspages.py:IMG_TTL` (ttl); items kept with the BI research store (bi_feed.RETENTION_DAYS); the picture a feed item names (media:content / thumbnail / image enclosure / first <img>) is fetched by key through /api/newsimg (https, at most 2 MB, images only) and kept 24 h in the raw cache
- **Rate limits**: none documented
- **Storage / export / ASK**: sqlite_cache / personal_use / public — só título, link, lead e a foto que o próprio feed indica; paywalled outlets are linked, never fetched (no article page is read)
- **Declared exceptions**: none
- **Declared gaps**: none
- **Routes checked against ai_exposure**: `^/api/top$`, `^/api/firs$`
- **Fixtures**: none; older tests: test_newspages.py; gap: captured Yahoo RSS in tests/fixtures/newspages_yahoo_aapl.xml
- **Canary**: `world_news`
- **Unverified**: nothing flagged

## GDELT DOC 2.0 (`gdelt`)

- **Kind**: news; SOURCES panel connector
- **Endpoints**: `https://api.gdeltproject.org/api/v2/doc/doc`
- **Auth**: none — open API, no key
- **Coverage**: Global news volume intensity (timelinevol) and average tone (timelinetone) back to 2017; recent headlines (~3 months, artlist: titles, links and metadata only — no full text)
- **Delay**: realtime — GDELT indexes monitored web coverage continuously (~15 min updates) (basis: docs)
- **Revisions**: timeline buckets and article list are refetched when cache expires
- **Automatic fallback**: none — stale cache on failure; local NEWS Brazil feed is independent
- **Manual alternatives**: none
- **Cache**: 6h `sources/gdelt.py:TIMELINE_TTL` (ttl); 15min `sources/gdelt.py:ARTLIST_TTL` (ttl)
- **Rate limits**: polite pacing: at most 1 request every 5 s per process; code gaps `GDELT` 5.0s
- **Storage / export / ASK**: sqlite_cache / personal_use / public — titles, links, volume and tone only (no full text); watch-list signals (/api/gdelt/signals?tickers=) are personal
- **Declared exceptions**: none
- **Declared gaps**: none
- **Routes checked against ai_exposure**: `^/api/gdelt/timeline$`, `^/api/gdelt/articles$`
- **Fixtures**: none; older tests: test_dg5_sources.py; gap: pure parsers covered by fixtures in test_dg5_sources.py
- **Canary**: `gdelt`
- **Unverified**: nothing flagged

## Deribit (opções e vol cripto) (`deribit`)

- **Kind**: market_data; SOURCES panel connector
- **Endpoints**: `https://www.deribit.com/api/v2/public`
- **Auth**: none — public JSON-RPC over HTTP, read-only, no key
- **Coverage**: BTC and ETH option chains (mark_iv, bid/ask/mark, OI, volume), DVOL 30d implied vol index history, historical volatility, perpetual and dated futures term structure / basis
- **Delay**: realtime — live exchange mark/book snapshots cached 2 min; DVOL daily candles cached 15 min (basis: code)
- **Revisions**: live book snapshots overwrite on refresh; closed DVOL daily candles are stable
- **Automatic fallback**: none — stale cache on failure; if Deribit HV is empty, 30d realized vol is computed from spot candles
- **Manual alternatives**: none
- **Cache**: 2min `sources/deribit.py:BOOK_TTL` (ttl); 15min `sources/deribit.py:DVOL_TTL` (ttl); 30min `sources/deribit.py:HV_TTL` (ttl)
- **Rate limits**: public REST rate limit ~20 req/s (paced to 4/s in code); code gaps `Deribit` 0.25s
- **Storage / export / ASK**: sqlite_cache / allowed / public — public market data, read-only
- **Declared exceptions**: none
- **Declared gaps**: none
- **Routes checked against ai_exposure**: `^/api/deribit/overview/([A-Za-z0-9.\-]+)$`, `^/api/deribit/chain/([A-Za-z0-9.\-]+)$`, `^/api/deribit/ivs/([A-Za-z0-9.\-]+)$`
- **Fixtures**: none; older tests: test_dg5_sources.py; gap: pure parsers covered by fixtures in test_dg5_sources.py
- **Canary**: `deribit`
- **Unverified**: nothing flagged

## Wikimedia Pageviews (`wikimedia`)

- **Kind**: alt; SOURCES panel connector
- **Endpoints**: `https://wikimedia.org/api/rest_v1/metrics/pageviews/per-article`
- **Auth**: none — open REST API; sends a descriptive User-Agent without personal data
- **Coverage**: Daily human (agent=user) Wikipedia pageviews per explicitly mapped company article (curated B3/US/crypto table + S&P 500 wikitext links); sources/wikiviews.py reads an article's whole daily history from 2015-07-01 in one call for ALTD (monthly = sum of complete months)
- **Delay**: eod — daily pageview counts published for completed UTC days (basis: docs)
- **Revisions**: daily counts are stable once published; cached 12 h
- **Automatic fallback**: none — stale cache on failure; unmapped tickers fail explicitly without guessing
- **Manual alternatives**: none
- **Cache**: 12h `sources/wikimedia.py:TTL` (ttl); 7d `sources/wikimedia.py:MAP_TTL` (ttl); 1d `sources/wikiviews.py:TTL` (ttl)
- **Rate limits**: polite pacing (0.2 s gap in code); code gaps `Wikimedia` 0.2s
- **Storage / export / ASK**: sqlite_cache / allowed / public — CC0 1.0; watch-list ranking (/api/attn/rank?tickers=) is personal
- **Declared exceptions**: none
- **Declared gaps**: none
- **Routes checked against ai_exposure**: `^/api/attn/([A-Za-z0-9._^=\-]+)$`, `^/api/altd/([A-Za-z0-9._%\-]+)/trend$`
- **Fixtures**: none; older tests: test_dg5_sources.py, test_altd_sources.py; gap: pure parsers covered by fixtures in test_dg5_sources.py and test_altd_sources.py
- **Canary**: `wikimedia`
- **Unverified**: nothing flagged

## StockTwits (`stocktwits`)

- **Kind**: alt; SOURCES panel connector
- **Endpoints**: `https://api.stocktwits.com/api/2/streams/symbol/{SYMBOL}.json`, `https://api.stocktwits.com/api/2/trending/symbols.json`
- **Auth**: none — public endpoints without a key; the worker's default User-Agent (a browser UA gets a Cloudflare challenge)
- **Coverage**: Bullish/Bearish labels and message times for a public universe (trending + ApeWisdom top + US news tickers + B3 ADRs, cap 60); only id/time/label stored, never bodies or users
- **Delay**: realtime — polled round-robin while an NTRD panel is open (stops 10 min after the last request) (basis: code)
- **Revisions**: messages can be deleted upstream; stored labels kept 30 days
- **Automatic fallback**: none — gaps in the polled spans show n/a, never 0
- **Manual alternatives**: none
- **Cache**: 30d `socialfeed.py:RETENTION_S` (ttl)
- **Rate limits**: undocumented; ~200/h observed — the poller spends at most 150 calls/h, 24 s apart; code gaps `StockTwits` 2.0s
- **Storage / export / ASK**: sqlite_cache / personal_use / public — uso pessoal; only labels/counts are shown; /api/ntrd?tickers= is personal
- **Declared exceptions**: none
- **Declared gaps**: none
- **Routes checked against ai_exposure**: `^/api/ntrd/([A-Za-z0-9.\-^]+)$`
- **Fixtures**: `stocktwits` (success, empty, revision, error); older tests: test_socialfeed.py
- **Canary**: `stocktwits`
- **Unverified**: rate

## ApeWisdom (`apewisdom`)

- **Kind**: alt; SOURCES panel connector
- **Endpoints**: `https://apewisdom.io/api/v1.0/filter/all-stocks/page/{N}`
- **Auth**: none — open API, no key
- **Coverage**: forum mention counts (24 h, with the previous 24 h), upvotes and rank for the top stocks (3 pages)
- **Delay**: delayed — rolling 24 h counts, refreshed upstream every few minutes; snapshotted hourly (basis: docs)
- **Revisions**: rolling counts; hourly snapshots kept 30 days
- **Automatic fallback**: none — stale cache on failure; tickers outside the top pages show n/a
- **Manual alternatives**: none
- **Cache**: 15min `sources/apewisdom.py:TTL` (ttl)
- **Rate limits**: no documented limit; polite pacing; code gaps `ApeWisdom` 1.0s
- **Storage / export / ASK**: sqlite_cache / personal_use / public — uso pessoal; counts only
- **Declared exceptions**: none
- **Declared gaps**: none
- **Routes checked against ai_exposure**: `^/api/ntrd/([A-Za-z0-9.\-^]+)$`
- **Fixtures**: `apewisdom` (success, empty, revision, error); older tests: test_socialfeed.py
- **Canary**: `apewisdom`
- **Unverified**: nothing flagged

## MetaTrader 5 da corretora (B3 tempo real) (`mt5`)

- **Kind**: market_data; SOURCES panel connector
- **Endpoints**: none (local)
- **Auth**: none — no key: the MetaTrader5 package (pack realtime) attaches to the terminal the user opened and logged in; PersonalBB never logs in, never stores broker credentials and never reads the account
- **Coverage**: B3 (and whatever the broker lists) from the user's MetaTrader 5: last / bid / ask (header), market depth as the broker sends it (DOM), prints with the aggressor side from the tick flags (TAS), M1…H1 bars with up to SPAN_MAX days per request (CHART intraday, /api/mt5/bars); no orders, positions, deals, history or account data
- **Delay**: realtime — as the terminal receives it from the broker; quote and book memo 0.5 s in memory (basis: code)
- **Revisions**: none: each read overwrites; bars as the terminal holds them
- **Automatic fallback**: none — when MT5 is not installed, closed, logged out or switched off, bidask / DOM / TAS / CHART keep their own sources (B3 header and book stay '—', intraday goes to brapi or Yahoo); a failing MT5 read of a served symbol answers its error
- **Manual alternatives**: none
- **Cache**: 0s `mt5feed.py:QUOTE_TTL` (ttl (memory)); 0s `mt5feed.py:BOOK_TTL` (ttl (memory)); 10s `mt5feed.py:STATUS_TTL` (ttl (memory)); nothing is persisted: no kv, no sqlite (intraday.py returns MT5 bars before its kv cache)
- **Rate limits**: none documented
- **Storage / export / ASK**: memory_only / personal_use / public — dados da corretora do usuário — uso pessoal, não distribuir; /api/mt5/status é diagnóstico (never)
- **Declared exceptions**: none
- **Declared gaps**: none
- **Routes checked against ai_exposure**: `^/api/mt5/quote/([A-Za-z0-9._$@#\-]{1,24})$`, `^/api/mt5/book/([A-Za-z0-9._$@#\-]{1,24})$`, `^/api/mt5/ticks/([A-Za-z0-9._$@#\-]{1,24})$`, `^/api/mt5/bars/([A-Za-z0-9._$@#\-]{1,24})$`
- **Fixtures**: none; older tests: test_mt5feed.py; gap: a fake MetaTrader5 module with recorded-shape answers inside test_mt5feed.py (no terminal in CI)
- **Canary**: none — needs the user's own logged-in terminal; never run unattended
- **Unverified**: coverage

## SUSEP SES (Estatísticas de Seguros) (`susep_ses`)

- **Kind**: alt; read by the worker, no SOURCES panel row
- **Endpoints**: `https://www2.susep.gov.br/download/estatisticas/BaseCompleta.zip`, `https://www2.susep.gov.br/menuestatistica/ses/principal.aspx`
- **Auth**: none — public open-data archive (HTTP Range member fetch), no key
- **Coverage**: Monthly direct/earned premiums, incurred claims, loss ratio, market share and top lines by insurer (BBSE3, PSSA3, CXSE3, IRBR3 + peers)
- **Delay**: scheduled — monthly SES base updated periodically by SUSEP (usually 1–2 months lag) (basis: code)
- **Revisions**: refetch replaces the reduced monthly table in kvcache
- **Automatic fallback**: none — stale kvcache copy served when SUSEP is unreachable
- **Manual alternatives**: none
- **Cache**: 1d `sources/susep.py:TTL` (ttl)
- **Rate limits**: none documented
- **Storage / export / ASK**: sqlite_cache / allowed / public — dados abertos SUSEP
- **Declared exceptions**: none
- **Declared gaps**: none
- **Routes checked against ai_exposure**: `^/api/skpi$`, `^/api/skpi/([A-Za-z0-9._\-]+)$`, `^/api/skpi/series/([A-Za-z0-9:_.\-]+)$`, `^/api/series/([A-Za-z0-9:%_.\-]+)$`
- **Fixtures**: none; older tests: test_sectorkpi.py; gap: covered by fixture CSVs in test_sectorkpi.py
- **Canary**: none — no canary yet
- **Unverified**: nothing flagged

## ANAC (Dados Estatísticos do Transporte Aéreo) (`anac_air`)

- **Kind**: alt; read by the worker, no SOURCES panel row
- **Endpoints**: `https://sistemas.anac.gov.br/dadosabertos/Voos%20e%20opera%C3%A7%C3%B5es%20a%C3%A9reas/Dados%20Estat%C3%ADsticos%20do%20Transporte%20A%C3%A9reo/Dados_Estatisticos.csv`
- **Auth**: none — public open-data CSV (HTTP Range tail slice), no key
- **Coverage**: Monthly airline RPK, ASK, load factor, paid passengers, departures and domestic RPK share (AZUL4, GOLL4 + LATAM peer)
- **Delay**: scheduled — monthly carrier filings published by ANAC (basis: code)
- **Revisions**: refetch replaces the reduced monthly table in kvcache
- **Automatic fallback**: none — stale kvcache copy served when ANAC is unreachable
- **Manual alternatives**: none
- **Cache**: 1d `sources/anac.py:TTL` (ttl)
- **Rate limits**: none documented
- **Storage / export / ASK**: sqlite_cache / allowed / public — dados abertos ANAC
- **Declared exceptions**: none
- **Declared gaps**: none
- **Routes checked against ai_exposure**: `^/api/skpi$`, `^/api/skpi/([A-Za-z0-9._\-]+)$`, `^/api/series/([A-Za-z0-9:%_.\-]+)$`
- **Fixtures**: none; older tests: test_sectorkpi.py; gap: covered by fixture CSV in test_sectorkpi.py
- **Canary**: none — no canary yet
- **Unverified**: nothing flagged

## ANS (Beneficiários por Operadora) (`ans_benef`)

- **Kind**: alt; read by the worker, no SOURCES panel row
- **Endpoints**: `https://dadosabertos.ans.gov.br/FTP/PDA/beneficiarios_vinculos_tipo_contratacao_vda/Beneficiarios_operadora_e_carteira.csv`, `https://dadosabertos.ans.gov.br/FTP/PDA/operadoras_de_plano_de_saude_ativas/Relatorio_cadop.csv`
- **Auth**: none — public open-data CSV, no key
- **Coverage**: Monthly medical-hospital and dental beneficiaries and medical market share by operator (HAPV3, RDOR3, PSSA3 + peers)
- **Delay**: scheduled — monthly ANS SIB consolidated release (basis: code)
- **Revisions**: refetch replaces the reduced monthly table in kvcache
- **Automatic fallback**: none — stale kvcache copy served when ANS is unreachable
- **Manual alternatives**: none
- **Cache**: 1d `sources/ans.py:TTL` (ttl)
- **Rate limits**: none documented
- **Storage / export / ASK**: sqlite_cache / allowed / public — dados abertos ANS
- **Declared exceptions**: none
- **Declared gaps**: none
- **Routes checked against ai_exposure**: `^/api/skpi$`, `^/api/skpi/([A-Za-z0-9._\-]+)$`, `^/api/series/([A-Za-z0-9:%_.\-]+)$`
- **Fixtures**: none; older tests: test_sectorkpi.py; gap: covered by fixture CSV in test_sectorkpi.py
- **Canary**: none — no canary yet
- **Unverified**: nothing flagged

## ANATEL (Acessos Móveis e Banda Larga Fixa) (`anatel_acessos`)

- **Kind**: alt; read by the worker, no SOURCES panel row
- **Endpoints**: `https://www.anatel.gov.br/dadosabertos/paineis_de_dados/acessos/acessos_telefonia_movel.zip`, `https://www.anatel.gov.br/dadosabertos/paineis_de_dados/acessos/acessos_banda_larga_fixa.zip`
- **Auth**: none — public open-data ZIPs (HTTP Range *_Colunas.csv fetch), no key
- **Coverage**: Monthly mobile accesses (total, postpaid/5G mix, share) and fixed broadband (total, fiber mix, share) for VIVT3, TIMS3, BRIT3, DESK3, FIQE3 + Claro peer
- **Delay**: scheduled — monthly telecom access files published by ANATEL (basis: code)
- **Revisions**: refetch replaces the reduced monthly table in kvcache
- **Automatic fallback**: none — stale kvcache copy served when ANATEL is unreachable
- **Manual alternatives**: none
- **Cache**: 1d `sources/anatel.py:TTL` (ttl)
- **Rate limits**: none documented
- **Storage / export / ASK**: sqlite_cache / allowed / public — dados abertos ANATEL
- **Declared exceptions**: none
- **Declared gaps**: none
- **Routes checked against ai_exposure**: `^/api/skpi$`, `^/api/skpi/([A-Za-z0-9._\-]+)$`, `^/api/series/([A-Za-z0-9:%_.\-]+)$`
- **Fixtures**: none; older tests: test_sectorkpi.py; gap: covered by fixture CSVs in test_sectorkpi.py
- **Canary**: none — no canary yet
- **Unverified**: nothing flagged

## ANP (Produção de Petróleo e Gás por Campo/Concessionário) (`anp_prod`)

- **Kind**: alt; read by the worker, no SOURCES panel row
- **Endpoints**: `https://www.gov.br/anp/pt-br/centrais-de-conteudo/dados-abertos/fase-de-desenvolvimento-e-producao`, `https://www.gov.br/anp/pt-br/centrais-de-conteudo/dados-abertos/arquivos/arquivos-fase-de-desenvolvimento-e-producao/informacoes-sobre-campos/extracao-campo-concessionarios.csv`
- **Auth**: none — public open-data CSVs, no key
- **Coverage**: Monthly working-interest oil (kbbl/d), natural gas (MMm3/d), total hydrocarbon (kboe/d) production and Brazil share for PETR4, PRIO3, RECV3, BRAV3
- **Delay**: scheduled — monthly well production published by ANP (basis: code)
- **Revisions**: refetch replaces the reduced monthly table in kvcache
- **Automatic fallback**: none — stale kvcache copy served when ANP is unreachable
- **Manual alternatives**: none
- **Cache**: 1d `sources/anp_prod.py:TTL` (ttl)
- **Rate limits**: none documented
- **Storage / export / ASK**: sqlite_cache / allowed / public — dados abertos ANP
- **Declared exceptions**: none
- **Declared gaps**: none
- **Routes checked against ai_exposure**: `^/api/skpi$`, `^/api/skpi/([A-Za-z0-9._\-]+)$`, `^/api/series/([A-Za-z0-9:%_.\-]+)$`
- **Fixtures**: none; older tests: test_sectorkpi.py; gap: covered by fixture CSVs in test_sectorkpi.py
- **Canary**: none — no canary yet
- **Unverified**: nothing flagged

## CONAB (Série Histórica de Safras de Grãos) (`conab_safras`)

- **Kind**: alt; read by the worker, no SOURCES panel row
- **Endpoints**: `https://portaldeinformacoes.conab.gov.br/downloads/arquivos/SerieHistoricaGraos.txt`
- **Auth**: none — public open-data text file, no key
- **Coverage**: Brazil crop-year production (Mt), planted area (Mha) and yield (kg/ha) for soybeans, corn, cotton lint, wheat and rice (context for SLCE3, AGRO3, TTEN3, SMTO3)
- **Delay**: scheduled — monthly CONAB crop-survey updates per safra (basis: code)
- **Revisions**: refetch replaces the crop-year summary in kvcache (7 days)
- **Automatic fallback**: none — stale kvcache copy served when CONAB is unreachable
- **Manual alternatives**: none
- **Cache**: 7d `sources/conab.py:TTL` (ttl)
- **Rate limits**: none documented
- **Storage / export / ASK**: sqlite_cache / allowed / public — dados abertos CONAB
- **Declared exceptions**: none
- **Declared gaps**: none
- **Routes checked against ai_exposure**: `^/api/skpi$`, `^/api/skpi/([A-Za-z0-9._\-]+)$`, `^/api/series/([A-Za-z0-9:%_.\-]+)$`
- **Fixtures**: none; older tests: test_sectorkpi.py; gap: covered by fixture file in test_sectorkpi.py
- **Canary**: none — no canary yet
- **Unverified**: nothing flagged

## ANTT SIADE (Produção Ferroviária por Origem e Destino) (`antt_siade`)

- **Kind**: alt; read by the worker, no SOURCES panel row
- **Endpoints**: `https://dados.antt.gov.br/dataset/438a5184-09db-49a3-88c8-0bad418b4409`
- **Auth**: none — public open-data CSV, no key
- **Coverage**: Rail cargo of one year (the 2026 file) by month, railway, product, origin and destination station, in tonnes and TKU. Read only on the import click of LAB 07; other years are pasted by the user
- **Delay**: scheduled — monthly file of the regulator; its publication lag was not measured (basis: unverified)
- **Revisions**: none kept: every import downloads the whole file again; a LAB version the user saves keeps the text it used
- **Automatic fallback**: none — no fallback and no cache: when ANTT does not answer the import fails and the user pastes the CSV
- **Manual alternatives**: none
- **Cache**: none declared
- **Rate limits**: none documented; code gaps `ANTT SIADE` 1.0s
- **Storage / export / ASK**: none / allowed / never — dados abertos ANTT; the text goes to the LAB 07 form and is kept only inside a version the user saves (lab.sqlite)
- **Declared exceptions**: none
- **Declared gaps**: none
- **Routes checked against ai_exposure**: `^/api/lab$`
- **Fixtures**: none; older tests: test_lab_data.py; gap: LAB 07 is tested on a local SIADE sample; the download itself has no fixture
- **Canary**: none — no canary yet
- **Unverified**: delay

## USDA WASDE (CSV mensal) e PSD de café, açúcar e carnes (`usda_wasde`)

- **Kind**: macro; read by the worker, no SOURCES panel row
- **Endpoints**: `https://www.usda.gov/sites/default/files/documents`, `https://apps.fas.usda.gov/psdonline/downloads`
- **Auth**: none — public files
- **Coverage**: World and US supply and demand from each WASDE report; PSD coffee, sugar, livestock and cotton by country (AGRI)
- **Delay**: scheduled — monthly, on the WASDE release day (basis: docs)
- **Revisions**: one file per report, so revisions are the difference between two files; PSD files are replaced whole
- **Automatic fallback**: none — stale kvcache copy when unreachable
- **Manual alternatives**: none
- **Cache**: 6h `sources/usda_wasde.py:TTL_LATEST` (ttl); 3d `sources/usda_wasde.py:PSD_TTL` (ttl)
- **Rate limits**: none documented
- **Storage / export / ASK**: sqlite_and_raw_cache / allowed / public — domínio público (governo dos EUA)
- **Declared exceptions**: none
- **Declared gaps**: none
- **Routes checked against ai_exposure**: `^/api/agri/([A-Z]+)/balance$`
- **Fixtures**: none; older tests: test_agri.py; gap: trimmed CSV rows inline in the test
- **Canary**: none — no canary yet
- **Unverified**: nothing flagged

## CONAB (levantamentos de safra, balanço e preços por UF) (`conab_surveys`)

- **Kind**: alt; read by the worker, no SOURCES panel row
- **Endpoints**: `https://portaldeinformacoes.conab.gov.br/downloads/arquivos`
- **Auth**: none — public open-data text files, no key
- **Coverage**: Brazil grain, coffee and cane surveys by state, supply and demand balance, last 12 months of prices by state (AGRI)
- **Delay**: scheduled — monthly crop surveys (coffee and cane a few times a year) (basis: code)
- **Revisions**: each survey is kept in the file; the price file holds the last 12 months
- **Automatic fallback**: none — stale kvcache copy when unreachable
- **Manual alternatives**: none
- **Cache**: 1d `sources/conab_surveys.py:TTL` (ttl)
- **Rate limits**: none documented
- **Storage / export / ASK**: sqlite_and_raw_cache / allowed / public — dados abertos CONAB
- **Declared exceptions**: none
- **Declared gaps**: none
- **Routes checked against ai_exposure**: `^/api/agri/([A-Z]+)/brazil$`, `^/api/agri/([A-Z]+)/market$`
- **Fixtures**: none; older tests: test_agri.py; gap: trimmed rows inline in the test
- **Canary**: none — no canary yet
- **Unverified**: nothing flagged

## IBGE SIDRA (LSPA, tabela 6588) (`ibge_lspa`)

- **Kind**: macro; read by the worker, no SOURCES panel row
- **Endpoints**: `https://apisidra.ibge.gov.br/values`
- **Auth**: none — public API, no key
- **Coverage**: Monthly estimate of Brazil's crop: production, planted and harvested area of the main crops (AGRI)
- **Delay**: scheduled — monthly, about five weeks after the reference month (basis: code)
- **Revisions**: each month revises the year's estimate; the last 13 months are read
- **Automatic fallback**: none — stale kvcache copy when unreachable
- **Manual alternatives**: none
- **Cache**: 1d `sources/sidra_lspa.py:TTL` (ttl)
- **Rate limits**: none documented
- **Storage / export / ASK**: sqlite_cache / allowed / public — dados públicos IBGE
- **Declared exceptions**: none
- **Declared gaps**: none
- **Routes checked against ai_exposure**: `^/api/agri/([A-Z]+)/brazil$`
- **Fixtures**: none; older tests: test_agri.py; gap: trimmed rows inline in the test
- **Canary**: none — no canary yet
- **Unverified**: nothing flagged

## USDA AMS (Grain Transportation, agtransport.usda.gov) (`usda_ams`)

- **Kind**: alt; read by the worker, no SOURCES panel row
- **Endpoints**: `https://agtransport.usda.gov/resource`
- **Auth**: none — public Socrata API, no app token
- **Coverage**: US grain barge rates and quotes, cash grain basis, Brazil soybean ocean and truck freight (BARG)
- **Delay**: scheduled — weekly (barge, basis), monthly (truck) and quarterly (ocean) report data (basis: docs)
- **Revisions**: refetch replaces the history
- **Automatic fallback**: none — stale kvcache copy when unreachable
- **Manual alternatives**: none
- **Cache**: 12h `sources/ams_transport.py:TTL` (ttl)
- **Rate limits**: none documented
- **Storage / export / ASK**: sqlite_cache / allowed / public — dados abertos do governo dos EUA; a base física é coletada pela AMS na GeoGrain
- **Declared exceptions**: none
- **Declared gaps**: none
- **Routes checked against ai_exposure**: `^/api/barg$`, `^/api/barg/basis$`, `^/api/barg/brazil$`
- **Fixtures**: none; older tests: test_barge.py; gap: synthetic rows in fixtures mode, trimmed rows in the test
- **Canary**: none — no canary yet
- **Unverified**: nothing flagged

## Fixings de bancos centrais (BoC, Norges, Riksbank, NBP, BoE, PBoC/CFETS, TCMB, BoI, CNB, BNR, BNM, BCRA, BanRep, BCCh, BCRP) (`cbank_fixings`)

- **Kind**: macro; read by the worker, no SOURCES panel row
- **Endpoints**: `https://www.bankofcanada.ca/valet/observations/group/FX_RATES_DAILY/json`, `https://data.norges-bank.no/api/data/EXR`, `https://api.riksbank.se/swea/v1/Observations/Latest/ByGroup/130`, `https://api.nbp.pl/api/exchangerates/tables/A`, `https://www.bankofengland.co.uk/boeapps/database/`, `https://www.chinamoney.com.cn/ags/ms/cm-u-bk-ccpr/CcprHisNew`, `https://www.tcmb.gov.tr/kurlar/`, `https://edge.boi.gov.il/FusionEdgeServer/sdmx/v2/data/`, `https://api.cnb.cz/cnbapi/exrates/daily`, `https://curs.bnr.ro/nbrfxrates10days.xml`, `https://api.bnm.gov.my/public/exchange-rate/`, `https://api.bcra.gob.ar/estadisticascambiarias/v1.0/`, `https://www.datos.gov.co/resource/32sa-8pi3.json`, `https://mindicador.cl/api/dolar`, `https://estadisticas.bcrp.gob.pe/estadisticas/series/api/`
- **Auth**: none — public APIs, no key (the Fed H.10 series go through the FRED entry)
- **Coverage**: Daily reference rates of each central bank against its own currency (FXFIX)
- **Delay**: eod — published on the business day, at each bank's hour; Riksbank latest day only (basis: docs)
- **Revisions**: refetch replaces the window
- **Automatic fallback**: none — a source that fails is reported and left out of the matrix
- **Manual alternatives**: none
- **Cache**: 6h `sources/cbank_fixings.py:TTL` (ttl)
- **Rate limits**: none documented
- **Storage / export / ASK**: sqlite_cache / allowed / public — estatísticas públicas dos bancos centrais, com atribuição
- **Declared exceptions**: none
- **Declared gaps**: none
- **Routes checked against ai_exposure**: `^/api/fxfix$`, `^/api/fxfix/pair$`
- **Fixtures**: none; older tests: test_fxfix.py; gap: synthetic rates in fixtures mode, trimmed samples in the test
- **Canary**: none — no canary yet
- **Unverified**: nothing flagged

## OpenFIGI mapping API (`openfigi`)

- **Kind**: internal; SOURCES panel connector
- **Endpoints**: `https://api.openfigi.com/v3/mapping`
- **Auth**: key_optional — OPENFIGI_API_KEY in the X-OPENFIGI-APIKEY header; without it 25 requests/min, 10 jobs per request
- **Coverage**: ISIN / ticker+exchange / FIGI to composite and share-class FIGI, name, listings per exchange (IDS)
- **Delay**: static — reference data, changes when a listing is created or retired (basis: docs)
- **Revisions**: a refetch after the cache week replaces the answer
- **Automatic fallback**: none — none: IDS shows the other identifiers and names the failure
- **Manual alternatives**: none
- **Cache**: 7d `secmaster.py:TTL` (ttl); kv secm:figi:<idType>:<value>:<exch>
- **Rate limits**: 25 requests/min and 10 jobs/request without a key; 25 per 6 s and 100 jobs with one (OpenFIGI docs); code gaps `OpenFIGI` 2.5s
- **Storage / export / ASK**: sqlite_cache / allowed / public — FIGI: padrão aberto (MIT)
- **Declared exceptions**: none
- **Declared gaps**: none
- **Routes checked against ai_exposure**: `^/api/ids/([A-Za-z0-9.\-:]+)$`
- **Fixtures**: none; older tests: test_dg4_ids.py; gap: tiny mapping answers inside test_dg4_ids.py
- **Canary**: none — no canary yet
- **Unverified**: nothing flagged

## GLEIF API (LEI) (`gleif`)

- **Kind**: internal; read by the worker, no SOURCES panel row
- **Endpoints**: `https://api.gleif.org/api/v1`
- **Auth**: none — keyless public API
- **Coverage**: LEI records (legal name, registeredAs = CNPJ for BR entities, GEM id), ISIN-LEI map, Level 2 direct/ultimate parents with reporting exceptions, direct children (IDS tree)
- **Delay**: scheduled — golden copy published several times a day (basis: docs)
- **Revisions**: a refetch after the cache week replaces the record
- **Automatic fallback**: none — none: IDS shows the other identifiers and names the failure
- **Manual alternatives**: none
- **Cache**: 7d `secmaster.py:TTL` (ttl); kv secm:gleif:...
- **Rate limits**: 60 requests/min (GLEIF API terms); code gaps `GLEIF` 1.0s
- **Storage / export / ASK**: sqlite_cache / allowed / public — CC0 1.0
- **Declared exceptions**: none
- **Declared gaps**: none
- **Routes checked against ai_exposure**: `^/api/ids/([A-Za-z0-9.\-:]+)/tree$`
- **Fixtures**: none; older tests: test_dg4_ids.py; gap: tiny lei-records answers inside test_dg4_ids.py
- **Canary**: none — no canary yet
- **Unverified**: nothing flagged

## Receita Federal - Dados Abertos CNPJ (`cnpj_rf`)

- **Kind**: filings; read by the worker, no SOURCES panel row
- **Endpoints**: `https://arquivos.receitafederal.gov.br/public.php/webdav`
- **Auth**: none — public Nextcloud share; HTTP Basic auth with the share token the Receita publishes (not a credential)
- **Coverage**: monthly Empresas / Estabelecimentos / Socios zips (about 7.6 GB), filtered to listed companies and their legal-entity group; phones and e-mails never read; natural-person partners kept for listed roots only
- **Delay**: scheduled — monthly snapshot (folder YYYY-MM) (basis: code)
- **Revisions**: each month is a full snapshot: the next load replaces the local database
- **Automatic fallback**: none — none: CNPJ panels say the base is not loaded
- **Manual alternatives**: none
- **Cache**: none declared; own file DATA_DIR/cnpj/cnpj.sqlite rebuilt by POST /api/cnpj/ingest; zips deleted after loading
- **Rate limits**: none documented
- **Storage / export / ASK**: raw_file_cache / allowed / public — dados abertos (Receita Federal); QSA de pessoas fisicas nunca vai para o ASK (/qsa: never)
- **Declared exceptions**: none
- **Declared gaps**: none
- **Routes checked against ai_exposure**: `^/api/cnpj/([A-Za-z0-9.\-]+)$`
- **Fixtures**: none; older tests: test_dg4_cnpj.py; gap: tiny latin-1 zips built inside test_dg4_cnpj.py
- **Canary**: none — monthly multi-GB files
- **Unverified**: nothing flagged

## Portal da Transparencia (CGU) - API de dados (`transparencia`)

- **Kind**: alt; SOURCES panel connector
- **Endpoints**: `https://api.portaldatransparencia.gov.br/api-de-dados`
- **Auth**: key_required — PORTAL_TRANSPARENCIA_KEY in the chave-api-dados header (free, e-mail sign-up)
- **Coverage**: federal executive contracts by supplier CNPJ, payments (phase 3) by beneficiary and year (GOVC)
- **Delay**: irregular — as agencies publish; payments daily (basis: docs)
- **Revisions**: a refetch after the cache day replaces the rows
- **Automatic fallback**: none — none: GOVC still shows PNCP and says the key is missing
- **Manual alternatives**: none
- **Cache**: 1d `govcontracts.py:TTL` (ttl); kv govc:<root>
- **Rate limits**: 90 requests/min 06:00-23:59, 300 at night (CGU); code gaps `Portal da Transparência` 0.7s
- **Storage / export / ASK**: sqlite_cache / allowed / public — dados abertos do governo federal
- **Declared exceptions**: none
- **Declared gaps**: none
- **Routes checked against ai_exposure**: `^/api/govc/([A-Za-z0-9.\-]+)$`
- **Fixtures**: none; older tests: test_dg4_govc.py; gap: tiny answers inside test_dg4_govc.py
- **Canary**: none — needs a key
- **Unverified**: nothing flagged

## PNCP - Portal Nacional de Contratacoes Publicas (busca) (`pncp`)

- **Kind**: alt; read by the worker, no SOURCES panel row
- **Endpoints**: `https://pncp.gov.br/api/search/`
- **Auth**: none — keyless; the portal's own search service (the consultation API has no supplier filter)
- **Coverage**: contracts of every sphere published under Lei 14.133/2021, matched by supplier CNPJ root (GOVC)
- **Delay**: irregular — as agencies publish (basis: docs)
- **Revisions**: a refetch after the cache day replaces the rows
- **Automatic fallback**: none — none: GOVC names the failure and shows the CGU half
- **Manual alternatives**: none
- **Cache**: 1d `govcontracts.py:TTL` (ttl); kv govc:<root>
- **Rate limits**: none documented; code gaps `PNCP` 1.0s
- **Storage / export / ASK**: sqlite_cache / allowed / public — dados abertos (PNCP)
- **Declared exceptions**: none
- **Declared gaps**: none
- **Routes checked against ai_exposure**: `^/api/govc/([A-Za-z0-9.\-]+)$`
- **Fixtures**: none; older tests: test_dg4_govc.py; gap: tiny search answers inside test_dg4_govc.py
- **Canary**: none — unofficial search service
- **Unverified**: delay

## Climate TRACE API (beta) (`climatetrace`)

- **Kind**: alt; read by the worker, no SOURCES panel row
- **Endpoints**: `https://api.climatetrace.org/v6`
- **Auth**: none — keyless beta API
- **Coverage**: emitting assets with owners (GEM ids) and t CO2e, owner search, country totals and sectors (CO2)
- **Delay**: scheduled — annual estimates; the record carries its year (basis: docs)
- **Revisions**: model re-runs replace estimates; a refetch after the cache month picks them up
- **Automatic fallback**: none — none: CO2 names the failure
- **Manual alternatives**: none
- **Cache**: 30d `co2.py:TTL` (ttl); kv co2:...
- **Rate limits**: beta API: keep volume low (Climate TRACE); code gaps `Climate TRACE` 0.5s
- **Storage / export / ASK**: sqlite_cache / allowed / public — CC BY 4.0 - cite Climate TRACE
- **Declared exceptions**: none
- **Declared gaps**: none
- **Routes checked against ai_exposure**: `^/api/co2/([A-Za-z0-9.\-]+)$`
- **Fixtures**: none; older tests: test_dg4_co2.py; gap: tiny answers inside test_dg4_co2.py
- **Canary**: none — beta API
- **Unverified**: nothing flagged

## TSSTORE (coletor local de séries / local time-series collector) (`tsstore_collector`)

- **Kind**: internal; read by the worker, no SOURCES panel row
- **Endpoints**: none (local)
- **Auth**: none — no source of its own: it calls intraday.fetch (1-minute bars: brapi with a token or Yahoo for B3, Yahoo with pre/post market for the US, Coinbase / Binance, perps, Yahoo for YF / FX / commodities) and quotes.py (end-of-day rows) — never MetaTrader 5 — so those sources' keys, throttles, breakers and the download cap apply
- **Coverage**: for the securities the user follows (W lists synced to ALRT, open ledger positions, enabled SALT price rules, extra ids): 1-minute bars of each completed session (5 days back after an absence), end-of-day quote rows (B3, US, weekday markets); roll-ups to 5-minute and 1-hour bars; gaps recorded, never filled
- **Delay**: scheduled — each security once per completed session (30 min after its capture window: B3 close + 15 min, US 20:00 New York), 24/7 markets every 6 h; the loop wakes every 5 min and yields to interactive downloads (basis: code)
- **Revisions**: append-only: an open day takes the source's latest value for a bar; a closed day is immutable and rows it lacks make a new file version that supersedes it
- **Automatic fallback**: none — none of its own: a failed fetch is retried with backoff (30 min doubling to 6 h) and the uncovered session becomes a gap with its reason when the day closes
- **Manual alternatives**: none
- **Cache**: 5min `tsstore.py:LOOP_SECONDS` (poll); 6h `tsstore.py:CRYPTO_EVERY` (poll (24/7 markets)); 30min `tsstore.py:SESSION_MARGIN` (delay after a capture window); files under DATA_DIR/tsstore (docs/tsstore.md), budget 8 GiB by default (settings:tsstore)
- **Rate limits**: none documented
- **Storage / export / ASK**: timeseries_store / personal_use / personal — uso pessoal: o arquivo guarda dados de fontes com licença de uso pessoal (Yahoo, brapi) e segue as listas do usuário; não distribuir
- **Declared exceptions**: none
- **Declared gaps**: none
- **Routes checked against ai_exposure**: `^/api/tsstore$`, `^/api/tsstore/bars/([A-Za-z0-9._^=\-]+)$`
- **Fixtures**: none; older tests: test_tsstore.py; gap: fake sources and a fake clock inside test_tsstore.py (no network)
- **Canary**: none — no source of its own: the sources it calls have theirs
- **Unverified**: nothing flagged

## Regulatory feeds (REGS) (`regs`)

- **Kind**: news; SOURCES panel connector
- **Endpoints**: `https://conteudo.cvm.gov.br/feed/legislacao.xml`, `https://www.gov.br/cvm/pt-br`, `https://www.bcb.gov.br/api/feed/app/normativos/normativos`, `https://www.bcb.gov.br/api/search/app/normativos/buscanormativos`, `https://www.bcb.gov.br/api/conteudo/app/normativos/exibenormativo`, `https://www.bcb.gov.br/api/conteudo/app/normativos/exibeoutrasnormas`, `https://www2.susep.gov.br/safe/scripts/bnweb/bnmapi.exe`, `https://previc.bnweb.org/scripts/bnweb/bnmapi.exe`, `https://normas.receita.fazenda.gov.br/api/indexacao/ato/pesquisar`, `https://dadosabertos.camara.leg.br/api/v2/proposicoes`, `https://legis.senado.leg.br/dadosabertos/processo`, `https://www.b3.com.br/pt_br/regulacao/oficios-e-comunicados/oficios-e-comunicados/`, `https://www.federalregister.gov/api/v1/documents.json`, `https://www.sec.gov/rules-regulations/rulemaking-activity`, `https://www.federalreserve.gov/feeds/bankinginfo-rss.xml`, `https://www.federalreserve.gov/feeds/press_enforcement.xml`, `https://www.occ.gov/rss/occ_bulletins.xml`, `https://public.govdelivery.com/topics/USFDIC_19/feed.rss`, `https://public.govdelivery.com/topics/USTREAS_49/feed.rss`, `https://public.govdelivery.com/topics/USTREAS_61/feed.rss`, `https://www.fincen.gov/news/index.xml`, `https://www.cftc.gov/RSS/RSSENF/rssenf.xml`, `https://www.cftc.gov/RSS/RSSST/rssst.xml`, `https://www.finra.org/rules-guidance/notices/rss`, `https://www.finra.org/media-center/newsreleases/rss`, `https://www.osfi-bsif.gc.ca/en/rss.xml`, `https://api.io.canada.ca/io-server/gc/news/en/v2`, `https://gazette.gc.ca/rss/p1-eng.xml`, `https://gazette.gc.ca/rss/p2-eng.xml`, `https://sidof.segob.gob.mx/dof/sidof/buscarNotas/titulo/`, `https://ec.europa.eu/commission/presscorner/api/rss`, `https://ec.europa.eu/info/law/better-regulation/brpapi/searchInitiatives`, `https://ec.europa.eu/commission/presscorner/api/documents`, `https://finance.ec.europa.eu/node/1408/rss_en`, `https://eur-lex.europa.eu/EN/display-feed.rss`, `https://www.eba.europa.eu/news-press/news/rss.xml`, `https://www.esma.europa.eu/press-news/consultations`, `https://www.eiopa.europa.eu/node/3/rss_en`, `https://www.bankingsupervision.europa.eu/rss/pub.html`, `https://www.srb.europa.eu/en/rss`, `https://www.europarl.europa.eu/rss/committee/econ/en.xml`, `https://www.consilium.europa.eu/en/rss/pressreleases.ashx`, `https://www.fca.org.uk/publications/rss.xml`, `https://www.bankofengland.co.uk/rss/prudential-regulation-publications`, `https://www.gov.uk/api/search.json`, `https://www.gov.uk/api/content`, `https://www.finma.ch/en/rss/news/`, `https://www.hkma.gov.hk/eng/other-information/rss/`, `https://www.sfc.hk/en/RSS-Feeds/`, `https://apps.sfc.hk/edistributionWeb/api/circular/content`, `https://download.asic.gov.au/asic-nga/data/`, `https://www.apra.gov.au/news-and-publications`, `https://www.rba.gov.au/rss/rss-cb-media-releases.xml`, `https://www.fsa.go.jp/fsaEnNewsList_rss2.xml`, `https://www.rbi.org.in/notifications_rss.xml`, `https://www.rbnz.govt.nz/feeds/news`, `https://www.bis.org/committees/`, `https://www.fsb.org/feed/`, `https://www.iosco.org/rss/rss.xml`, `https://www.ifrs.org/`, `https://news.google.com/rss/search`
- **Auth**: none — public RSS / Atom / JSON APIs of regulators, gazettes and legislatures, no key (sec.gov requests carry the user's SEC_USER_AGENT when it is set)
- **Coverage**: about 98 official feeds by region (Brazil, Americas, EU/UK/CH, APAC, global standard setters) plus 22 BI regulator feeds copied from bi_item (MIRRORS): rules, proposals, consultations with comment deadlines, guidance, enforcement, legislation; title, link, lead <= 300 characters, references, deadlines and effective dates; official abstracts <= 2000 characters only where the licence allows reuse
- **Delay**: realtime — as each regulator publishes; polled on each feed's interval (60 min to 12 h); the Federal Register lags the agencies' own releases by days (basis: code)
- **Revisions**: items keyed by canonical link; a feed that re-surfaces an edited item updates title, lead and dates (updated_at) and keeps first_seen
- **Automatic fallback**: none — a feed that fails shows its error in REGS → Sources and its interval doubles (at most 6 h); the others keep working
- **Manual alternatives**: none
- **Cache**: 50000min `sources/regulatory_feeds.py:MAX_BYTES` (cap); 30d `regs_brief.py:DOC_TTL` (official text of API sources); regs_item is the archive (no age pruning; regs.MAX_ITEMS cap); conditional GET with ETag / Last-Modified; AI briefs cached in kv ai:regs:
- **Rate limits**: none documented
- **Storage / export / ASK**: sqlite_cache / personal_use / public — official publications: title, link and lead; each feed's licence remark is in the registry; official text shown only for public-domain / OGL / EU reuse / CC BY / official acts
- **Declared exceptions**: none
- **Declared gaps**: none
- **Routes checked against ai_exposure**: `^/api/regs/items$`, `^/api/regs/home$`, `^/api/regs/item/([0-9a-f]{20})$`
- **Fixtures**: none; older tests: test_regs.py, test_regs_brief.py, test_regs_classify.py, test_regfeeds_br.py, test_regfeeds_amer.py, test_regfeeds_eu.py, test_regfeeds_apac.py; gap: many dialects: real excerpts per feed in tests/fixtures/regs/, tested by the test_regfeeds_* modules, not the 4-case shape
- **Canary**: none — about 98 feeds: REGS → Sources (/api/regs/feeds) shows each feed's last poll and error
- **Unverified**: delay

## Chicago Fed CARTS (varejo semanal) (`carts`)

- **Kind**: alt; read by the worker, no SOURCES panel row
- **Endpoints**: `https://data.chicagofed.org/cfed-drm-chicago/CARTS`, `https://api.data.chicagofed.org/CARTS/retail-and-food-services-sales-ex-auto-csv.csv`
- **Auth**: none — public files behind chicagofed.org's CARTS page (found through the site's JSON manifest), no credential
- **Coverage**: US retail and food services ex autos (Chicago Fed Advance Retail Trade Summary): weekly index (weeks ending on the 7th/14th/21st/28th) and monthly values (Census MARTS/MRTS where published, the CARTS projection for the nowcast month); seasonally adjusted US$ millions at a monthly rate; no category split
- **Delay**: scheduled — weekly releases after each CARTS week; the lag was not measured (basis: unverified)
- **Revisions**: every release re-estimates recent weeks and the projection; published Census months replace the projection (code: carts.monthly_from)
- **Automatic fallback**: `fred` (SPEND varejo semanal) — FRED series CARTS (the same weekly values, rounded) when the manifest and the CSV fail; the series then says origin fred and carries a note; only a fresh FRED answer is used: when FRED too serves just its own old copy, the previous CARTS record is served as stale
- **Manual alternatives**: none
- **Cache**: 12h `sources/carts.py:TTL` (ttl); kv spend:carts:v1 (kvcache: the stale copy is served when a refresh fails)
- **Rate limits**: none documented; code gaps `Chicago Fed` 1.0s
- **Storage / export / ASK**: sqlite_cache / personal_use / public — © Chicago Fed (FRED marks CARTS as copyrighted): uso pessoal com citação, não distribuir
- **Declared exceptions**: none
- **Declared gaps**: none
- **Routes checked against ai_exposure**: `^/api/spend/series$`, `^/api/spend/heatmap$`
- **Fixtures**: none; older tests: test_spend_sources.py, test_spend.py; gap: synthetic CARTS-shaped data in fixtures mode; parsers tested offline with inline samples in test_spend_sources.py
- **Canary**: `carts`
- **Unverified**: delay

## Stone Índice do Varejo (IVS e Abrasel-Stone) (`stone_ivs`)

- **Kind**: alt; read by the worker, no SOURCES panel row
- **Endpoints**: `https://conteudo.stone.com.br/indice-do-varejo/`, `https://conteudo.stone.com.br/wp-content/uploads`
- **Auth**: none — public page and CSV downloads, no credential
- **Coverage**: Brazil retail in Stone's merchant base (card, voucher and Pix sales in physical stores): general index (narrow, broad, income- and credit-sensitive), 8 activities and restaurants (Abrasel-Stone); deflated volume index, not seasonally adjusted, with Stone's own y/y; monthly, Brasil rows only
- **Delay**: scheduled — monthly, early in the next month; the lag was not measured (basis: unverified)
- **Revisions**: a release may restate history; the whole CSV is re-read on every refresh
- **Automatic fallback**: none — none: the CSV links are scraped from the page, else the usual upload paths of recent months are tried (stone_ivs.guess_links); a failed refresh serves the cached copy; when only the Abrasel-Stone file fails, the previous restaurants series is kept and served as stale with its download time (record key 'kept')
- **Manual alternatives**: none
- **Cache**: 12h `sources/stone_ivs.py:TTL` (ttl); kv spend:stone:v1
- **Rate limits**: none documented; code gaps `Stone` 1.0s
- **Storage / export / ASK**: sqlite_cache / personal_use / public — arquivos públicos da Stone sem licença declarada: uso pessoal com citação, não distribuir
- **Declared exceptions**: none
- **Declared gaps**: none
- **Routes checked against ai_exposure**: `^/api/spend/series$`, `^/api/spend/heatmap$`
- **Fixtures**: none; older tests: test_spend_sources.py, test_spend.py; gap: synthetic Stone-shaped data in fixtures mode; parsers tested offline with inline samples in test_spend_sources.py
- **Canary**: `stone_ivs`
- **Unverified**: delay

## IBGE PMC por atividade (SIDRA) (`ibge_pmc`)

- **Kind**: macro; read by the worker, no SOURCES panel row
- **Endpoints**: `https://apisidra.ibge.gov.br/values/t/8882/n1/all/v/7169,11709/p/last%20132/c11046/56734/c85/all`
- **Auth**: none — open API
- **Coverage**: PMC retail sales volume (2022 = 100, not seasonally adjusted) with IBGE's y/y: narrow and broad totals (tables 8880 / 8881) and activities (8882, plus vehicles, construction materials and cash & carry from 8883); 132 months
- **Delay**: scheduled — IBGE release calendar, about 5-6 weeks after the month (basis: docs)
- **Revisions**: recent months are revised at each release; the whole window is re-read on refresh
- **Automatic fallback**: none — none: a failed refresh serves the cached table (stale)
- **Manual alternatives**: none
- **Cache**: 12h `sources/sidra_pmc.py:TTL` (ttl); kv spend:pmc:<table>:v1
- **Rate limits**: none documented; code gaps `IBGE SIDRA` 1.0s
- **Storage / export / ASK**: sqlite_cache / allowed / public — dados públicos do IBGE, citar a fonte
- **Declared exceptions**: none
- **Declared gaps**: none
- **Routes checked against ai_exposure**: `^/api/spend/series$`, `^/api/spend/heatmap$`
- **Fixtures**: none; older tests: test_spend_sources.py, test_spend.py; gap: synthetic PMC-shaped data in fixtures mode; parser tested offline with inline SIDRA rows in test_spend_sources.py
- **Canary**: none — the ibge_sidra canary watches the SIDRA API; sidra_pmc.test() reads table 8880
- **Unverified**: nothing flagged

## BCB Pix por CNAE do recebedor (Olinda) (`bcb_pix`)

- **Kind**: alt; read by the worker, no SOURCES panel row
- **Endpoints**: `https://olinda.bcb.gov.br/olinda/servico/Pix_DadosAbertos/versao/v1/odata/CnaePorteRecebedor`
- **Auth**: none — open data (Olinda OData), no credential
- **Coverage**: Pix person-to-business payments (P2B) by the receiver's CNAE section A-U: R$ and transaction counts summed per month from 2020-11 (launch of Pix)
- **Delay**: scheduled — a month appears a few days after it ends and keeps changing for a while (seen live 2026-12-03); the latest month is flagged provisional (basis: unverified)
- **Revisions**: recent months change: each refresh re-reads the last 3 months, and the whole history every 30 days (code)
- **Automatic fallback**: none — none: a failed refresh serves the cached monthly sums (stale)
- **Manual alternatives**: none
- **Cache**: 12h `sources/bcb_pix.py:TTL` (ttl); 30d `sources/bcb_pix.py:FULL_EVERY` (full re-read); kv spend:pix:v1 holds only the monthly sums per section
- **Rate limits**: none documented; code gaps `BCB Pix` 1.0s
- **Storage / export / ASK**: sqlite_cache / allowed / public — ODbL (dadosabertos.bcb.gov.br): citar a fonte
- **Declared exceptions**: none
- **Declared gaps**: none
- **Routes checked against ai_exposure**: `^/api/spend/series$`, `^/api/spend/heatmap$`
- **Fixtures**: none; older tests: test_spend_sources.py, test_spend.py; gap: synthetic sums in fixtures mode; aggregation tested offline with inline Olinda rows in test_spend_sources.py
- **Canary**: none — no canary yet: bcb_pix.test() reads the last complete month
- **Unverified**: delay

## NY Fed EHI (gasto por faixa de renda) (`nyfed_ehi`)

- **Kind**: alt; read by the worker, no SOURCES panel row
- **Endpoints**: `https://www.newyorkfed.org/medialibrary/research/interactives/data/economic-heterogeneity-indicators/downloads/ehi-national-data.xlsx`
- **Auth**: none — public spreadsheet
- **Coverage**: Economic Heterogeneity Indicators: y/y spending by household income band (<$40k / $40-125k / $125k+) for retail, food & beverage and gasoline, nominal and real, monthly (Numerator receipt panel)
- **Delay**: scheduled — monthly; the latest month was 3-4 months old on 2026-12-03 (basis: unverified)
- **Revisions**: the workbook is re-read whole on refresh; history may be restated
- **Automatic fallback**: none — none: a failed refresh serves the cached parse (stale)
- **Manual alternatives**: none
- **Cache**: 1d `sources/nyfed_ehi.py:TTL` (ttl); kv spend:ehi:v1 (the parsed spending sheets only)
- **Rate limits**: none documented
- **Storage / export / ASK**: sqlite_cache / allowed / public — uso com citação (NY Fed)
- **Declared exceptions**: none
- **Declared gaps**: none
- **Routes checked against ai_exposure**: `^/api/spend/cohorts$`, `^/api/spend/series$`
- **Fixtures**: none; older tests: test_spend_sources.py, test_spend.py; gap: synthetic cohorts in fixtures mode; xlsx reader tested offline with an in-memory workbook in test_spend_sources.py
- **Canary**: none — no canary yet: nyfed_ehi.test() checks the six spending sheets
- **Unverified**: delay

## Tranco (domain popularity rank) (`tranco`)

- **Kind**: alt; read by the worker, no SOURCES panel row
- **Endpoints**: `https://tranco-list.eu/api/ranks/domain/{domain}`
- **Auth**: none — keyless 'Alpha' API (an account is only needed to create custom lists)
- **Coverage**: Daily Tranco rank of each mapped domain (top 1M, global, pay-level domains; a 30-day blend of CrUX, Cloudflare Radar, Umbrella, Majestic and Farsight). The API answers about the last 30-40 days: the longer history is what the daily ALTD capture keeps (altd_web_rank). A rank, never visits
- **Delay**: eod — a new list every day; the newest rank is the previous day's (basis: code)
- **Revisions**: a published day's rank never changes; methodology breaks in 2020-04 and 2023-08-01
- **Automatic fallback**: none — stale cache on failure; the ranks already captured stay in altd_web_rank
- **Manual alternatives**: none
- **Cache**: 12h `sources/tranco.py:TTL` (ttl)
- **Rate limits**: one query per second (HTTP 429 above); paced 1.1 s in code; code gaps `Tranco` 1.1s
- **Storage / export / ASK**: sqlite_cache / personal_use / public — the list includes CC BY-NC data (Cloudflare Radar): personal use; the capture table is PERSONAL (its universe includes user-added tickers)
- **Declared exceptions**: none
- **Declared gaps**: none
- **Routes checked against ai_exposure**: `^/api/altd/([A-Za-z0-9._%\-]+)/trend$`
- **Fixtures**: none; older tests: test_altd_sources.py, test_altd_capture.py; gap: parser, paced fetch and capture covered offline in test_altd_sources.py / test_altd_capture.py
- **Canary**: `tranco`
- **Unverified**: nothing flagged

## Google Trends (unofficial web API) (`gtrends`)

- **Kind**: alt; read by the worker, no SOURCES panel row
- **Endpoints**: `https://trends.google.com/trends/`, `https://trends.google.com/trends/api/explore`, `https://trends.google.com/trends/api/widgetdata/multiline`
- **Auth**: none — no key: the session cookie (NID) of the public home page, kept in memory for an hour; nothing personal is sent
- **Coverage**: Search interest 0-100 (relative to each request's peak, sampled) of up to 5 terms per request: weekly over 5 years / 12 months, daily over 3 / 1 months, per country or worldwide; the terms come from the ALTD entity mapping. Search interest, never traffic
- **Delay**: delayed — the current week (or day) is included and marked partial (isPartial) (basis: code)
- **Revisions**: every request is re-sampled and rescaled to its own peak: a refetch can move the whole series by a few points
- **Automatic fallback**: none — stale cache on failure; an HTTP 429 starts a 60 s back-off and two in a row stop the calls until the next UTC day; a session Google marks as automated (USER_TYPE_SCRAPER, every try from the dev PC on 2026-12-03) gets no data call and stops the calls until the next UTC day too
- **Manual alternatives**: none
- **Cache**: 1d `sources/gtrends.py:TTL` (ttl); 1h `sources/gtrends.py:COOKIE_TTL` (ttl (memory))
- **Rate limits**: undocumented (unofficial endpoint): one request sequence at a time, >= 8 s apart, at most 30 calls a UTC day; code gaps `Google Trends` 8.0s
- **Storage / export / ASK**: sqlite_cache / personal_use / public — unofficial Google endpoint (grey-zone terms): personal use, tiny volume, never redistributed
- **Declared exceptions**: none
- **Declared gaps**: none
- **Routes checked against ai_exposure**: `^/api/altd/([A-Za-z0-9._%\-]+)/trend$`
- **Fixtures**: none; older tests: test_altd_sources.py; gap: explore / multiline parsers, cookie flow and 429 back-off covered offline in test_altd_sources.py
- **Canary**: none — none: Google marks scripted sessions as automated (USER_TYPE_SCRAPER on every try from the dev PC on 2026-12-03), so a daily check would only repeat that; the official Google Trends API (alpha, by application) would replace this module behind the same interest() shape
- **Unverified**: nothing flagged

## App stores (iTunes RSS charts, iTunes lookup, Google Play page) (`appstores`)

- **Kind**: alt; read by the worker, no SOURCES panel row
- **Endpoints**: `https://itunes.apple.com/{cc}/rss/topfreeapplications/limit=100/json`, `https://itunes.apple.com/lookup`, `https://play.google.com/store/apps/details`
- **Auth**: none — keyless public endpoints; nothing personal is sent
- **Coverage**: iOS top free / top grossing charts (100 apps, overall and per genre) per storefront; iOS rating count, average rating and version per app and storefront (lookup, up to 200 ids a call); Google Play installs counter (global), ratings, score and reviews of an app page. Rating counts are not downloads; no Google Play chart ranks
- **Delay**: delayed — as the stores serve them at capture time; the iTunes lookup sits behind a 24 h CDN cache that its d=<date> parameter defeats (basis: code)
- **Revisions**: none: counters only grow (a reset is flagged by altd_capture.counter_flows); each daily capture is a new dated row
- **Automatic fallback**: none — stale cache on failure, never stored as a new capture; a failed app is retried at the next pass
- **Manual alternatives**: none
- **Cache**: 6h `sources/appstores.py:CHART_TTL` (ttl); 6h `sources/appstores.py:LOOKUP_TTL` (ttl); 6h `sources/appstores.py:PLAY_TTL` (ttl)
- **Rate limits**: Apple documents about 20 lookup calls a minute; RSS and Play undocumented (1 s / 2 s in code); code gaps `Apple App Store RSS` 1.0s, `Apple iTunes Lookup` 4.0s, `Google Play` 2.0s
- **Storage / export / ASK**: sqlite_cache / personal_use / public — unofficial Apple / Google endpoints: personal use, low volume; the capture tables are PERSONAL (user-added tickers)
- **Declared exceptions**: none
- **Declared gaps**: none
- **Routes checked against ai_exposure**: `^/api/altd/([A-Za-z0-9._%\-]+)/trend$`
- **Fixtures**: none; older tests: test_altd_sources.py, test_altd_capture.py; gap: RSS / lookup / Play parsers covered offline in test_altd_sources.py
- **Canary**: `itunes_rss`
- **Unverified**: nothing flagged

## All the Places (store-locator listings) (`alltheplaces`)

- **Kind**: alt; read by the worker, no SOURCES panel row
- **Endpoints**: `https://data.alltheplaces.xyz/runs/latest.json`, `https://data.alltheplaces.xyz/runs/history.json`, `https://alltheplaces-data.openaddresses.io/runs/{run_id}/stats/_results.json`, `https://alltheplaces-data.openaddresses.io/runs/{run_id}/stats/{spider}.json`
- **Auth**: none — open files (S3 / CDN), no key
- **Coverage**: Weekly runs of thousands of store-locator spiders: listing count per spider since the 2021-11-13 run (_results.json); per-country counts, errors, finish reason and finish time from the 2025-03-22 run (per-spider stats). Store counts (listings), never visits; spiders break and get renamed
- **Delay**: scheduled — a run starts every Saturday; each spider finishes 0-8 days later and its finish_time is the as-of date (basis: code)
- **Revisions**: a finished run never changes; altd_capture keeps one row per run, spider and country (altd_store_count)
- **Automatic fallback**: none — stale cache on failure; an invalid run (no features, too many errors, not finished) carries the spider's last valid count, flagged
- **Manual alternatives**: none
- **Cache**: 6h `sources/alltheplaces.py:LATEST_TTL` (ttl); 1d `sources/alltheplaces.py:HISTORY_TTL` (ttl); run results are not cached: altd_capture stores the mapped spiders' rows once per run (altd_store_count, altd_atp_run)
- **Rate limits**: undocumented; paced 1 s in code (the one-off history backfill reads the ~175 runs before 2025-03-22 once for the whole capture universe (_results.json), then the ~90 later runs per spider set (per-spider stats)); code gaps `All the Places` 1.0s
- **Storage / export / ASK**: sqlite_cache / personal_use / public — scraped store-locator data: personal use, never redistributed (docs/altd-plan.md section 6); the capture tables are PERSONAL
- **Declared exceptions**: none
- **Declared gaps**: none
- **Routes checked against ai_exposure**: `^/api/altd/([A-Za-z0-9._%\-]+)/trend$`
- **Fixtures**: none; older tests: test_altd_sources.py, test_altd_capture.py; gap: run / results / stats parsers and the backfill covered offline in test_altd_sources.py / test_altd_capture.py
- **Canary**: `atp_latest`
- **Unverified**: nothing flagged

## Not data sources

- license.py: Supabase project of the account backend (auth, licence, vault sync) — see docs/auth-v2.md
- tsmirror.py: the same project's Storage bucket and Edge Function pbb-tsstore (remote copy of the time-series store) — see docs/tsstore-mirror.md
