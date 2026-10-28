# Inexpensive paid data sources for PersonalBB's gaps

Research only: nothing was bought, no accounts were created and no trials were started. All pages were **checked on 2026-10-28**. Every price below is quoted as the page showed it that day. Prices change, so check again before you subscribe.

**Coverage labels**
- **verified (how)**: confirmed from a symbol list, a public product page, a keyless demo call or the vendor's documentation.
- **claimed**: the vendor's marketing says so, but nothing public confirms it for B3.

**Budget rule:** up to about US$ 50/month or R$ 250/month per source. No FX conversion is applied; each price is in the currency the page shows.

**Effort:** S = up to 1 day, M = 2–5 days, L = more than a week. Function names are the app's current mnemonics: EST, OBT, HIVG, OPT, DEB, RELS, CAL, SI, DOCS, NEWS/CN, AIR, SHIP, FIN, DESC. A new screen is written as "new …".

---

## 1. Summary table

| # | Gap | Recommended source | Plan / price | B3 coverage | Licence notes | Effort | Unlocks |
|---|-----|--------------------|--------------|-------------|---------------|--------|---------|
| 1 | Consensus estimates, recommendations, targets, surprises | **Now, free:** Finnhub free tier (key already configured): `/stock/earnings` and `/calendar/earnings`. **Paid:** EODHD *Fundamentals Data Feed*. | Finnhub: US$ 0. EODHD: US$ 59.99/mo billed monthly, or US$ 599.90/yr (= US$ 49.99/mo). | US: verified (EODHD demo key on AAPL returned `Earnings.History` with epsEstimate and surprisePercent, a `Trend` block with analyst counts and revisions, and `AnalystRatings` with TargetPrice). **B3: claimed only.** | EODHD: the pricing-page packages are "intended for personal use only". | Finnhub: S. EODHD: M. | EST gets a market-consensus column next to the user's own estimates, plus a surprise history. New ERN-style earnings table. |
| 2 | Earnings call transcripts | **Alpha Vantage** `EARNINGS_CALL_TRANSCRIPT`, free key first. Fallback for Brazilian ADRs: **EarningsCall** Starter. | AV: free (25 requests/day) or Premium US$ 49.99/mo (75 req/min). EarningsCall: US$ 60/mo, 20% off on annual billing. | AV: US verified (demo returned the IBM 2024Q1 transcript by speaker); BR ADRs not verified. EarningsCall: **BR ADRs verified** on public company pages: ABEV 31 calls since Q4 2018, SBS 27 since Q1 2020, WEGZY 15 since Q1 2023, PBR 11 since Q1 2024. No B3-only tickers (`/e/bvmf/...` and `/e/sao/...` return 404). | AV: terms page not machine-readable, so check it. EarningsCall: individual plans. | M | New transcript viewer with AI summaries through the existing ASK/ai pipeline. Link from DOCS/CN. |
| 3 | Credit ratings and changes | **No affordable API exists.** Use free **CVM IPE** "Dados Econômico-Financeiros → Relatório de Agência de Rating". Sovereigns: Damodaran's annual table (free; EODHD resells the same data). | Free | Verified: the IPE 2026 file has **375** "Relatório de Agência de Rating" filings, and **488** rating-related filings from 203 companies once other categories are included. | Public data | M for list and links; L for parsing grades out of the PDFs | DEB/RELS/DOCS get a "rating reports" list per issuer. CAL/ECON get sovereign ratings. |
| 4 | M&A deal data | **No affordable source with deal terms exists.** FMP Starter's "Latest M&A" is only a list of SEC filings. Free route: EDGAR forms (S-4, SC TO-T, DEFM14A, 8-K items 1.01/2.01), CVM Fatos Relevantes, and CADE "atos de concentração". | FMP Starter US$ 29/mo, or US$ 19/mo billed annually (adds little over EDGAR) | FMP: US only (SEC-based) | FMP personal licence | M | New M&A screen built from EDGAR and CVM filings |
| 5 | Debentures, CRI and CRA: terms, cash flows, price history | **No affordable source exists.** ANBIMA Feed End User costs R$ 1,144.16/mo for debentures and R$ 778.03/mo for CRI & CRA. Free route: save ANBIMA's daily file every day so history builds up from now, and keep SND (debentures.com.br) for terms and event schedules. | Free (accumulate locally) | n/a | ANBIMA End User plan: own database and internal reports only | S | DEB price/rate history grows from today. |
| 6 | Historical B3 options, IV and Greeks | **brapi Pro, already paid.** Option chains can be fetched for any past `date`, plus per-series OHLC/bid/ask history and IV/Greeks history. | Already paying: R$ 139.99/mo billed monthly (promo; list price R$ 199.99), or R$ 1,399.90/yr | **Verified:** a keyless PETR4 chain for `date=2015-06-01` returned 70 series. `/options/analytics/history` returned daily IV and Greeks (CRR model) for one series. Docs: "histórico… começa em 2009". | brapi paid plans are aimed at production apps | M | **OBT** on real past premiums instead of model prices. **HIVG** backfill becomes daily instead of weekly. |
| 7 | Real-time B3 quotes and intraday history | **Intraday:** brapi Pro (already paid). For deeper history: EODHD *EOD+Intraday*. **Real-time:** OpLab PRO, only if latency matters. | EODHD: US$ 29.99/mo, or US$ 299.90/yr (= US$ 24.99/mo). OpLab PRO: R$ 185/mo, or R$ 154.17/mo billed annually. | brapi: verified with the keyless PETR4 sandbox (1m bars ≈ 1 month, 5m/15m ≈ 2 months, 1h ≈ 2 years). EODHD: "Other exchanges: 5-minute and 1-hour intervals available from October 2020" (B3 claimed). OpLab: B3-only product; real-time quotes in the platform verified on the plans page, but **API latency unverified**. | OpLab: "A API é de uso individual… não podem ser distribuídos". EODHD: personal use. | M (EODHD), L (OpLab) | HP/GD/CHART intraday; real-time quotes in watchlists |
| 8 | US point-in-time fundamentals, float, daily short volume | **Sharadar** Fundamentals (personal) for point-in-time data. **Free** for the rest: FINRA Reg SHO daily files for short volume, and Massive Stocks Basic for float, short volume and short interest. | Sharadar: US$ 29/mo for 10 years (US$ 299/yr) or US$ 39/mo for full history (US$ 399/yr). Massive Basic and FINRA: free. | US only | Sharadar: Personal Use License only. Massive: individual use. | Sharadar M; FINRA S | FIN gets as-reported (ARQ/ARY/ART) history; SI gets daily US short volume. |
| 9 | International fundamentals | **EODHD Fundamentals Data Feed** (same subscription as #1) | US$ 59.99/mo or US$ 49.99/mo billed annually | **Verified listing:** the public SA exchange page shows 2,103 active tickers, and the PETR4.SA page shows fundamentals "available with plans that include the Fundamentals API". Field depth for B3 not verified. | Personal use | M | FIN/DESC/COMP for Europe, Asia and LatAm |
| 10 | Full-text news licensed for display | **No affordable source exists.** The only licensed full-text option found is Benzinga via Massive at **US$ 99/mo** per dataset (US, individual use). Marketaux (US$ 29/mo) returns snippets only. NewsAPI: "full article content" is not available on any plan. Nothing found for Brazil. | n/a | none | n/a | n/a | Keep titles and leads. CVM Fatos Relevantes (free, full text) are already in DOCS. |
| 11 | Economic release consensus (actual vs forecast) | **EODHD Economic Events** (in the Fundamentals plan from #1). Cheaper US-only alternative: FMP Starter. BR monthly IPCA consensus: BCB Focus (free, already used). | Included in #1. FMP Starter: US$ 29/mo or US$ 19/mo annual (economic calendar limited to a 1-year range). | EODHD: fields actual/previous/estimate/change, "available from 2020"; **BR not confirmed**. FMP: sample response has an `estimate` field; global (sample shows SG). | Personal use | S–M | CAL gets "Consenso", "Real" and "Surpresa" columns. |
| 12 | BR corporate calendar (earnings dates) | **Free:** CVM IPE "Calendário de Eventos Corporativos". Paid alternative: EODHD earnings calendar (in #1). | Free | **Verified:** IPE 2026 has 525 calendar filings from 209 companies. EODHD for .SA: claimed. | Public data | M (the filings are documents that must be parsed) | New earnings-dates view; CAL company events |
| 13 | B3 securities lending beyond ~21 sessions | **No affordable source exists.** B3 UP2DATA is "disponível apenas para Pessoas Jurídicas". Free route: save the daily files from now on. | Free | n/a | n/a | S | SI history grows from today. |
| 14 | Premium ship and aircraft data | **FlightAware AeroAPI Personal** (pay per use). AIS: **VesselFinder** credits, only if AISStream falls short. | AeroAPI: no monthly minimum, "up to $5 free per month", e.g. US$ 0.005 per result set for `/flights/{ident}` and US$ 0.05 for searches. VesselFinder: €330 for 10,000 credits, valid 12 months. | n/a | AeroAPI Personal: personal or academic use only, **no historical data**. VesselFinder: prices exclude VAT. | S–M | AIR flight details and routes; SHIP vessel particulars and port calls |

---

## 2. Best bundle

**Core: one new subscription, about US$ 50/month.**

| Item | Cost | Gaps it closes |
|------|------|----------------|
| brapi Pro (keep it) | Already paid: R$ 139.99/mo monthly promo, or R$ 1,399.90/yr = R$ 116.66/mo | 6 (OBT/HIVG on real option history), 7 (intraday up to about 2 years at 1h) |
| **EODHD Fundamentals Data Feed** | **US$ 599.90/yr = US$ 49.99/mo**, or US$ 59.99 billed monthly | 1 (US verified, BR to test), 9, 11 (US, BR to test), 12 (alongside the free CVM calendar) |
| Alpha Vantage free key | US$ 0 (25 requests/day) | 2 for US (and maybe ADRs) |
| Free routes (no subscription) | US$ 0 | 3 (CVM rating reports), 5 and 13 (store daily files), 8 (FINRA short volume, Massive float), 12 (CVM calendar), BCB Focus for 11 |

**New monthly spend: US$ 49.99** (annual billing) on top of brapi Pro.

Before paying for a year, consider one paid month of EODHD (US$ 59.99, "minimum of one month") to check that `.SA` tickers really return `Earnings`/`AnalystRatings` and that `country=BR` economic events exist. If they don't, the EODHD subscription still covers gap 9 and the US side of gaps 1 and 11.

**Optional add-ons, in order of value per real:**
1. **EarningsCall Starter**, US$ 60/mo (20% off annual): only if Alpha Vantage lacks the Brazilian ADR calls. Coverage is verified for ABEV, SBS, WEGZY and PBR.
2. **Sharadar Fundamentals**, US$ 29–39/mo: only if US point-in-time backtests matter.
3. **OpLab PRO**, R$ 154.17/mo annual or R$ 185 monthly: only if real-time B3 quotes are worth it. Check API latency first (see open questions).
4. **FlightAware AeroAPI Personal**: pay per use, and the first US$ 5/month is free.

---

## 3. Provider details

### brapi.dev (current paid source)
- **URLs:** https://brapi.dev/pricing, https://brapi.dev/docs/opcoes.mdx, https://brapi.dev/openapi.json, https://brapi.dev/faq/quais-sao-os-timeframes-disponiveis. Checked 2026-10-28.
- **Plans**

  | Plan | Monthly billing | Annual billing | Requests | History | Refresh |
  |------|-----------------|----------------|----------|---------|---------|
  | Gratuito | R$ 0 | – | 15,000/mo | 3 months | every 30 min |
  | Startup | **R$ 119.99/mo** (list R$ 149.99, "20% OFF") | R$ 1,199.90/yr (R$ 99.99/mo) | 150,000/mo | 1 year | every 15 min |
  | Pro | **R$ 139.99/mo** (list R$ 199.99, "30% OFF") | R$ 1,399.90/yr (R$ 116.66/mo) | 500,000/mo, 16 concurrent, 20 symbols per request | "Mais de 10 anos" | every 5 min |

- **Pro data:** "Opções de ações (fim de dia) — Diário · Histórico desde 2009"; options on futures (EOD, 1 year); FIIs; Tesouro since 2005; quarterly fundamentals from 2009; insider transactions. No real-time data: "As cotações são atualizadas… a cada 5 minutos no Pro."
- **Endpoints the app already calls** (`sidecar/.../sources/brapi_options.py`): `/options/expirations`, `/options/chain`, `/options/analytics`, `/options/historical`, `/options/analytics/history`.
- **Not yet used for OBT:** `/options/chain` takes a `date` parameter. Verified keyless: PETR4 on 2015-06-01 returned 70 series with OHLC, bid and ask. `/options/analytics/history` returns daily IV, delta, gamma, theta, vega, rho, model `cox-ross-rubinstein` and a confidence flag. Data is published at about 21:00 Brasília time.
- **Intraday (keyless PETR4 sandbox):** 1m bars from 2026-09-28 (about 1 month); 5m and 15m from 2026-08-31 (about 2 months); 1h from 2024-10-29 (about 2 years). The FAQ still says "até 7 dias", which looks outdated.
- **Missing:** consensus estimates, ratings, debentures, CRI/CRA, lending, transcripts.
- **Licence:** paid plans are aimed at "apps, fintechs, portais, análises e automações em produção". Data comes from public sources (CVM, BCB, Tesouro). Refund within 7 days on the first subscription.
- **B3:** native.

### EODHD (eodhd.com)
- **URLs:** https://eodhd.com/pricing, https://eodhd.com/exchange/SA, https://eodhd.com/financial-summary/PETR4.SA, https://eodhd.com/financial-apis/intraday-historical-data-api, https://eodhd.com/financial-apis/economic-events-data-api, https://eodhd.com/financial-apis/commercial-vs-personal-license-use, https://eodhd.com/financial-apis/credit-and-sovereign-risk-data-api. Checked 2026-10-28.
- **Personal plans**

  | Plan | Monthly | Annual | What it adds |
  |------|---------|--------|--------------|
  | Free | US$ 0 | – | 20 calls/day, 1 year of history |
  | EOD Historical (All-World) | US$ 19.99 | US$ 199.00/yr (US$ 16.58/mo) | EOD prices, 30+ years |
  | EOD+Intraday (All-World Extended) | US$ 29.99 | US$ 299.90/yr (US$ 24.99/mo) | Intraday bars, 15-min delayed live data, US/EU WebSocket for 50 tickers |
  | **Fundamentals Data Feed** | **US$ 59.99** | **US$ 599.90/yr (US$ 49.99/mo)** | See below |
  | ALL-IN-ONE | US$ 99.99 | US$ 999.90/yr (US$ 83.33/mo) | Everything |

- **Fundamentals Data Feed includes:** global fundamentals, the corporate calendar (earnings, IPOs, splits), economic data, sovereign credit risk (sovereign ratings come from the annual Damodaran dataset, which is free at its source), insider transactions, news, and Economic Events "available from 2020" with actual/previous/estimate/change.
- **Limits:** 100,000 API calls/day and 1,000/min on paid plans. A fundamentals request costs 10 calls; intraday and news cost 5.
- **Add-ons:** Corporate Events Calendar & News US$ 19.99/mo; US options US$ 29.99/mo.
- **Licence:** "The packages on the pricing page are intended for personal use only."
- **News caveat:** articles are aggregated from third parties (links point to Yahoo Finance and others). The demo returned a `content` field with up to about 3,400 characters. Display rights over third-party text are not stated, so do not treat this as licensed full text.
- **B3:** exchange `SA` (MIC BVMF) lists 2,103 active tickers, and PETR4.SA has a fundamentals page (verified via the public pages). Analyst estimates, ratings and calendar entries for `.SA`: **claimed / not verified** (the demo key is limited to US tickers).

### Financial Modeling Prep (FMP)
- **URLs:** https://site.financialmodelingprep.com/pricing-plans, https://site.financialmodelingprep.com/terms-of-service, https://site.financialmodelingprep.com/developer/docs/stable/economics-calendar, https://site.financialmodelingprep.com/developer/docs/stable/latest-mergers-acquisitions. Checked 2026-10-28.
- **Personal plans**

  | Plan | Monthly | Annual billing | Calls | 30-day bandwidth | Coverage |
  |------|---------|----------------|-------|------------------|----------|
  | Basic | US$ 0 | – | 250/day | 500 MB | Sample symbols |
  | Starter | US$ 29 | US$ 19/mo | 300/min | 20 GB | US only; 5 years of history |
  | Premium | US$ 69 | US$ 49/mo | 750/min | 50 GB | US, UK and Canada; 30+ years; intraday; corporate calendars |
  | Ultimate | US$ 139 | US$ 99/mo | 3,000/min | 150 GB | Global; earnings call transcripts; bulk |

- **Plan matrix details (from the comparison table):**
  - *Financial Estimates:* Starter is "Max 10 responses, annual only, US"; Premium covers US/UK/CA; Ultimate is global.
  - *Price Target Summary/Consensus and Stock Grades:* Starter US; Premium US/UK/CA; Ultimate full.
  - *Earnings Report:* Starter US.
  - *Earnings Transcript:* Ultimate only.
  - *Economic Data Releases Calendar:* Starter "range up to 1 year"; Premium and Ultimate full.
  - *Latest M&A:* Starter full; *Search M&A:* Premium and up.
  - *Share Float:* Starter US.
- **Docs facts:** the economic calendar returns `previous`, `estimate`, `actual` and `impact` (UTC), with a maximum 90-day range per call. The FAQ says "we do not provide credit rating data". M&A data comes from SEC filings.
- **Licence:** personal licence covers an individual's "own personal, non-business and non-commercial purposes". You may not "integrate the Data… into any tools or applications accessible by any third parties". The licence also says "may not copy or download any content… except with the prior written approval", which is ambiguous for a local cache. Display or redistribution requires a separate agreement.
- **B3:** claimed under Ultimate ("Full Global Coverage"). FMP has a sign-in-gated page for PETR4.SA, so the symbol exists in its universe, but no data was visible.

### Finnhub (paid tiers)
- **URLs:** https://finnhub.io/pricing (prices read from the page's embedded `serverData`), https://finnhub.io/static/swagger.json, https://finnhub.io/docs/api/economic-calendar. Checked 2026-10-28.
- **Plans**

  | Plan | Price | Billing | Notes |
  |------|-------|---------|-------|
  | Fundamental-1 | US$ 50/month **per market** | Quarterly | — |
  | Fundamental-2 | US$ 200/month per market | Annual | — |
  | **Estimate-1** | **US$ 75/month per market** | Quarterly | 300 calls/min; recommendation trends, price target, upgrades/downgrades, EPS surprises (10 years), EPS and revenue estimates (10 years history + 1 quarter forward), earnings calendar |
  | Estimate-2 | US$ 200/month per market | Annual | — |
  | Economic-1 | US$ 50/month | Quarterly | Global economic data up to 50 years; global economic calendar, 10 years |
  | Market data Basic / Standard / Professional | US$ 49.99 / 129.99 / 199.99 per month | Quarterly | — |
  | All-in-one | US$ 3,500/month | — | — |

- **Licence:** "Personal Use" on all self-serve plans.
- **Markets:** self-serve covers US, Canada, London, India and Germany. Other markets: "Email us at support@finnhub.io to set it up". **B3 is not self-serve.**
- **Fundamental plans:** "do NOT include access to Earnings call transcripts". Transcripts cover "US, UK, European, Australian and Canadian companies".
- **Economic calendar:** the swagger lists actual/estimate/prev/impact, but also says "Historical events and surprises are available for Enterprise clients". This conflicts with Economic-1's "10 years" (see open questions).
- **Free tier (already used for quotes, metrics, recommendations and news):** the docs nav does not tag *EPS Surprises* (`/stock/earnings`) or *Earnings Calendar* (`/calendar/earnings`, which has an `international` flag) as Premium. The app does not call either yet, so this is a free improvement for US names.

### Massive (formerly Polygon)
- **URLs:** https://massive.com/pricing (plan JSON embedded in the page), https://massive.com/docs/llms.txt, plus each endpoint's "Plan Access" section. Checked 2026-10-28.
- **Personal ("Individual use only") plans**

  | Plan | Monthly | Notes |
  |------|---------|-------|
  | Stocks Basic | US$ 0 | 5 calls/min, EOD data, 2 years |
  | Stocks Starter | US$ 29 | Unlimited calls, 15-min delayed, 5 years |
  | Stocks Developer | US$ 79 | 10 years |
  | Stocks Advanced | US$ 199 | 20+ years |
  | Options Starter / Developer / Advanced | US$ 29 / 79 / 199 | — |
  | Financials & Ratios (stand-alone) | US$ 29 | — |
  | Benzinga datasets (news with full text, analyst ratings, consensus, earnings) | US$ 99/month per dataset | — |
  | TMX / Wall Street Horizon corporate events | US$ 99/month | — |

  Annual billing saves 20%.
- **Free on Stocks Basic:** short volume, short interest and float ("Included in all Stocks plans"). Float is the latest value only, with no history.
- **Financials are not point-in-time:** `filing_date` is "the date of the most recent SEC filing that included this period's data".
- **B3:** none.

### Sharadar
- **URLs:** https://sharadar.com/subscribe, https://sharadar.com/docs/fundamentals, https://sharadar.com/fundamentals, https://sharadar.com/terms. Checked 2026-10-28.
- **Prices (USD)**

  | Product | 5 years | 10 years | Full history |
  |---------|---------|----------|--------------|
  | Fundamentals | US$ 19/mo or US$ 199/yr | US$ 29/mo or US$ 299/yr | US$ 39/mo or US$ 399/yr |
  | Prices | US$ 9/mo or US$ 99/yr | US$ 19/mo or US$ 199/yr | US$ 39/mo or US$ 299/yr |
  | Bundle | US$ 29/mo or US$ 299/yr | US$ 49/mo or US$ 399/yr | US$ 69/mo or US$ 499/yr |

- **Point-in-time:** "Point-in-time/As-Reported financials available via AR dimension observations (ARQ/ARY/ART)". Nearly 18,000 US tickers, including delisted ones, back to 1998. Guest checkout is allowed.
- **Licence:** Personal Use License only, for natural persons.
- **B3:** none.

### Alpha Vantage
- **URLs:** https://www.alphavantage.co/premium/, https://www.alphavantage.co/documentation/. Checked 2026-10-28.
- **Plans:** free key with 25 requests/day. Monthly: 75 req/min US$ 49.99; 150 req/min US$ 99.99; 300 req/min US$ 149.99; 600 req/min US$ 199.99; 1,200 req/min US$ 249.99. Annual plans give "2 months off" (e.g. US$ 499/yr for 75 req/min).
- **Verified with the demo key:** `EARNINGS_CALL_TRANSCRIPT` (IBM 2024Q1, speaker turns with titles; "over 15 years of history… turn-by-turn sentiment") and `EARNINGS_ESTIMATES` (EPS average/high/low, analyst count, revisions). The docs nav lists *Earnings History*, *Earnings Calendar* and *News & Sentiment* without a Premium tag.
- **B3 and Brazilian ADRs:** not verified.
- **Licence:** the terms page could not be read from its HTML, so check personal-use and caching terms.

### EarningsCall (earningscall.biz)
- **URLs:** https://earningscall.biz/api-pricing and the company pages https://earningscall.biz/e/nyse/s/pbr, …/nyse/s/abev, …/nyse/s/sbs, …/otc/s/wegzy. Checked 2026-10-28.
- **Individual plans, per month**

  | Plan | Price | Rate limit | Adds |
  |------|-------|------------|------|
  | Starter | US$ 60 | 10/min | Calendar and basic transcript |
  | Premium | US$ 69 | 20/min | Speakers, word timestamps, Q&A split |
  | Ultimate | US$ 129 | 50/min | Audio |
  | Ultimate+ | US$ 155 | 250/min | Real-time notifications |

  Annual billing saves 20%. Full refund within 7 days of the first payment if fewer than 1,000 calls were made.
- **Coverage:** "9,000+ companies"; history "back to the year 2020" for most.
- **Brazilian ADRs (verified):** ABEV (31 calls), SBS (27), WEGZY (15), PBR (11), and pages exist for VALE and ITUB.
- **Not verified:** language (PT or EN call) and Brazilian companies without ADRs.

### API Ninjas
- **URLs:** https://api-ninjas.com/pricing, https://api-ninjas.com/api/earningscalltranscript, https://api-ninjas.com/api/earningscalendar. Checked 2026-10-28.
- **Plans:**
  - Developer: US$ 59/mo, or US$ 39/mo billed yearly. 100,000 calls/mo. Commercial use yes. **"Data caching/storing allowed: No".**
  - Business: US$ 149, or US$ 99 yearly. 1M calls. Caching allowed.
  - Free: 3,000 calls/mo, no commercial use, attribution required.
- **Transcripts:** premium only. Developer gets "the most recent 5 years"; "8,000 companies… from 2005".
- **Earnings calendar:** consensus EPS and revenue on premium plans.
- **B3:** not stated, so unknown.
- **Fit:** the caching ban on Developer conflicts with PersonalBB's caching design.

### OpLab (B3 options platform with an API)
- **URLs:** https://oplab.com.br/planos, https://apidocs.oplab.com.br/. Checked 2026-10-28.
- **Plans:**
  - ONE: R$ 97/mo monthly, or R$ 83.08/mo annual.
  - **PRO: R$ 185/mo monthly, or R$ 154.17/mo annual** ("R$ 370 de desconto no ano"). PRO includes "Acesso via API".
  - All plans: "Cotações em tempo real — Ações e Opções B3".
- **API (v3):** quotes, option chains, Black-Scholes, rankings, `/market/historical/{symbol}/{resolution}` (minute/hour/day bars), and `/market/historical/options/{spot}/{from}/{to}` (premium, Greeks, IV, BS price per day).
- **Licence:** "A API é de uso individual e os dados obtidos através dela não podem ser distribuídos sem prévia autorização."
- **Unverified:** user permissions include a "DELAYED" flag, so API latency and history depth are not confirmed.

### FlightAware AeroAPI
- **URL:** https://www.flightaware.com/commercial/aeroapi/. Checked 2026-10-28.
- **Personal tier:** no monthly minimum; "up to $5 free per month" (US$ 10 for ADS-B feeders); 10 result sets/min; **no historical data**; storage and derivatives "for personal or academic purposes only".
- **Other tiers:** Standard has a US$ 100/mo minimum; Premium US$ 1,000/mo.
- **Per-result-set fees (1 set = 15 records):**
  - `/flights/{ident}`: US$ 0.005
  - `/flights/{id}/position`: US$ 0.010
  - `/flights/{id}/track`: US$ 0.012
  - `/flights/search`: US$ 0.050

### VesselFinder API
- **URL:** https://api.vesselfinder.com/pricing. Checked 2026-10-28.
- **Credit packs:** 10,000 credits €330; 20,000 €625; 50,000 €1,470. Credits expire 12 months after purchase. Prices exclude VAT.
- **Credit costs:** AIS position 1 credit (terrestrial) or 10 (satellite); MasterData 3 credits; PortCalls 1–2 credits.
- **Flat-fee subscriptions** (VesselsList, LiveData): price not shown.

### Tiingo (paid)
- **URL:** https://www.tiingo.com/about/pricing. Checked 2026-10-28.
- **Plans:** Power for individuals US$ 30/mo or US$ 300/yr; internal commercial use US$ 50/mo or US$ 499/yr. 10,000 requests/hour; 100,000/day; 40 GB/month.
- **Gaps:** News API keeps 3 months of queryable history. The fundamentals API is an "add-on… contact sales". No estimates.
- **Fit:** closes none of the gaps.

### Marketaux and NewsAPI (news)
- **Marketaux** (https://www.marketaux.com/pricing): Basic US$ 29/mo (US$ 24 annual), Standard US$ 49 (US$ 41), Pro US$ 99 (US$ 83). Returns metadata and snippets, not full text.
- **NewsAPI** (https://newsapi.org/pricing): Business US$ 449/mo. "Is the full article content available with any plan? No."
- Both checked 2026-10-28.

### Free sources found during research (they close gaps at no cost)
- **CVM IPE** (https://dados.cvm.gov.br/dados/CIA_ABERTA/DOC/IPE/DADOS/ipe_cia_aberta_2026.zip, 1.77 MB). Downloaded and counted 2026-10-28:
  - "Calendário de Eventos Corporativos": 525 filings from 209 companies.
  - "Relatório de Agência de Rating": 375 filings.
  - Occasionally "Transcrição Call de Resultados" (for example, a 2T26 transcript).
- **FINRA Reg SHO daily short volume** (https://cdn.finra.org/equity/regsho/daily/CNMSshvolYYYYMMDD.txt): the 2026-10-27 file returned HTTP 200 with fields Date, Symbol, ShortVolume, ShortExemptVolume, TotalVolume and Market.
- **Massive Stocks Basic** (free): float, short volume and short interest.
- **CADE:** the gov.br Conecta catalog (https://www.gov.br/conecta/catalogo/sistemas/controle-e-transparencia) lists a CADE "Atos de Concentração" API. It may be restricted to government bodies (see open questions).

---

## 4. Too expensive or not suitable

| Source | Price / status (checked 2026-10-28) | Reason |
|--------|-------------------------------------|--------|
| ANBIMA Feed (https://feed.anbima.com.br/en/) | End User, monthly: Debentures R$ 1,144.16; CRI & CRA R$ 778.03; Government bonds R$ 686.50; Indexes R$ 1,144.16; Indexes+ R$ 1,830.66 | 3–5× over budget. Otherwise the right source for gap 5 (long debenture/CRI/CRA history). |
| B3 UP2DATA (https://www.b3.com.br/…/up2data/central-de-ajuda/contratacao-e-precos.htm) | "Disponível apenas para Pessoas Jurídicas" | Not available to individuals. Prices are in the Política Comercial. |
| Fintz (https://fintz.com.br/#/precos) | Enterprise R$ 12,500/mês (20,000 calls/month); individual plan only through a contact form | Far over budget. Mostly overlaps brapi. |
| Trading Economics API (https://tradingeconomics.com/api/pricing.aspx) | Standard US$ 199/mo billed monthly (US$ 49 trial week; 15% off quarterly, 25% off yearly); Professional US$ 399 | Consensus calendar is good, but 4× over budget. 500 API requests/month on Standard. |
| Twelve Data (https://twelvedata.com/pricing) | Grow US$ 79/mo, Pro US$ 229, Ultra US$ 999 (yearly saves 17%) | Analyst data only on Ultra. Grow's licence is display-only: data "cannot be programmatically processed, stored". |
| FMP Ultimate | US$ 139/mo, or US$ 99/mo annual | Global estimates and transcripts, but about 2× the budget. Revisit if the budget grows. |
| EODHD ALL-IN-ONE | US$ 99.99/mo, or US$ 83.33/mo annual | Fundamentals Data Feed already covers the gaps. |
| Finnhub Estimate-1 | US$ 75/mo per market, billed quarterly | Over budget, and B3 is not self-serve. |
| Finnhub transcripts | Not in any self-serve plan (enterprise) | Price not shown. |
| Benzinga via Massive | US$ 99/mo per dataset | The only licensed full-text news found, but 2× the budget and US only. |
| Datalastic (https://datalastic.com/pricing/) | Starter €199/mo (20,000 credits), Growth €569, Developer Pro €679 | Over budget. AISStream (free) plus VesselFinder credits is cheaper. |
| MarineTraffic API (https://www.marinetraffic.com/en/p/api-services) | Page did not render any pricing in the browser | Unverifiable; historically sales-quoted. |
| Economatica | No public price. A 2020 public-university contract shows R$ 5,825.00/month (from a search-result snippet; the PDF was not opened) | Institutional pricing. |
| Quantum (Quantum Axis) | No public price | Institutional platform. |
| ComDinheiro (Nelogica) | No public price found | Institutional; terms PDF only. |
| Cedro Technologies (Market Data / Crystal Data Feed) | "Fale com um especialista" | B3-authorised vendor with real-time data, but price only on request. |
| Nelogica ProfitDLL / DataSolution | No price on public pages | Not self-serve. |
| Dados de Mercado API (https://www.dadosdemercado.com.br/api/docs) | Contact api@dadosdemercado.com.br | No public price; data overlaps brapi (no estimates, ratings or debentures). |
| Uqbar (https://uqbar.com.br/planos) | Plans page renders no prices; "Agende uma demonstração" | Institutional CRI/CRA/FIDC platform. |
| Status Invest / Investidor10 | No official API found | Scraping is not licensed. |
| Nasdaq Data Link (Zacks estimates) | Price not visible without login | Institutional-oriented. Sharadar is sold direct and cheaper. |
| Eulerpool (claims a credit-ratings API) | Blocked by a Cloudflare bot check; not bypassed | Unverifiable. |

---

## 5. Open questions and unverifiable claims

1. **B3 consensus estimates.** No affordable source was verified for Brazilian consensus EPS, ratings or target prices. EODHD (`.SA` Earnings/AnalystRatings) and FMP Ultimate (global) only claim it. A one-month EODHD test (US$ 59.99) would settle it for EODHD.
2. **EODHD for Brazil.** Economic Events for `country=BR`, earnings calendar entries for `.SA`, and B3 intraday ("other exchanges… from October 2020") are all unverified, because the demo key returns "Forbidden" outside its sample tickers.
3. **Alpha Vantage transcript coverage** for PBR, VALE, ITUB and other Brazilian ADRs is unverified (the demo key is IBM-only). The Alpha Vantage terms page could not be read.
4. **EarningsCall:** does it carry the Portuguese or the English call for Brazilian ADRs?
5. **OpLab API latency and depth.** The API schema shows a "DELAYED" permission flag, and intraday history depth is not documented publicly. Confirm with OpLab before relying on it for real time.
6. **brapi intraday depth.** It was measured with the keyless PETR4 sandbox (1m ≈ 30 days, 5m/15m ≈ 60 days, 1h ≈ 2 years), while the FAQ says "até 7 dias". Confirm with the Pro token.
7. **Finnhub's economic calendar.** The Economic-1 plan lists "Global Economic Calendar — 10 years", but the swagger says "Historical events and surprises are available for Enterprise clients".
8. **FMP's personal licence** says "may not copy or download any content… except with the prior written approval". It is unclear whether a local cache counts.
9. **ANBIMA Feed for individuals.** A 2020 news item says individuals can subscribe, but today's page shows End User prices without saying who can buy.
10. **The CADE "Atos de Concentração" API** in the gov.br Conecta catalog may be available to government bodies only. Not tested.
11. **Credit ratings for debentures.** It is unverified whether SND (debentures.com.br) or ANBIMA Data pages carry the current rating per issue. The CVM IPE rating reports are issuer-level PDFs.
12. **Economatica's R$ 5,825/month** comes from a search-result snippet of a 2020 university contract (PDF not opened). It is not a current personal price.
13. **API Ninjas** coverage of B3 or Brazilian ADRs is not stated.
