# PersonalBB backlog and claims

Shared by every Claude session working in this folder. **Before starting a task, claim it here** (owner +
date) and skip anything someone else already claimed; mark it done when it lands. Priorities come from the
blueprint's feature matrix (Deliverable 3): P0 = core analyst terminal, P1 = next, P2 = optional.

Owners: **A** = session "Application setup optimization" (connectors, news, UI shell) ·
**B** = session "Simplistic project tasks" (options, FII, insiders, futures) ·
**C** = session "personalbb-f1" (macro data: FX fixings, Focus, series browser; took #4/#5/#13 from A on 2026-10-28
while A was idle — A, message personalbb-f1 if you had started any of them).

## P0 — open (claimed 2026-10-28)

| # | Feature (blueprint row) | Gap today | Owner | Status |
|---|---|---|---|---|
| 1 | Historical price table (`HP`) | no daily table view | A | done |
| 2 | Beta, correlation calculators (`BETA`, `CORR`) | none | A | done |
| 3 | Price chart *with studies* | no SMA/EMA/Bollinger/RSI/MACD | A | done |
| 4 | FX cross-rate matrix and fixings (`FXC`) | `CROSS` (alias FXC): PTAX (Olinda, all bulletins) or ECB matrix, never mixed; VAR, bid/ask/mid, past dates; `SERIES PTAX:EUR`/`ECB:BRL` history | C | done |
| 5 | Economic forecasts / consensus (Focus, `ECFC`) | `FOCUS` (alias ECFC): report table with weekly behaviour + 5-day median, `COPOM` path vs target, `MENSAL` + 12m ahead, history per indicator/year | C | done |
| 6 | Government bond table (`BBT`) + YAS validation | no Tesouro Direto list; DU/252 engine not checked against Tesouro prices | B | done — `TD` (brapi Pro Tesouro), engine matches published PU to the cent (LTN/NTN-F/NTN-B/NTN-B-P), STN worked examples reproduced; `/api/vna` feeds BOND; BOND uses `method="stn"` |
| 7 | Performance: TWR + benchmarks | PERF: daily TWR (conta/carteira modes), CDI, Ibovespa or VS any ticker, vol, max DD, monthly table; PORT shows TWR | A | done |
| 8 | Comparative and total-return analysis | `TRA` (alias RET): up to 8 securities of any market, total return (proceeds reinvested on the ex date) or price only, rebased chart, proceeds contribution, ann. return, vol, max DD, DY 12m, returns by period and by calendar year; `/api/tr/<ticker>` for other screens | A | done |
| 9 | Dividend **and split** history | splits/bonuses not shown | A | done |
| 10 | Financial statements **ratios** | DRE margins only; no ROE/ROIC/leverage/EV-EBITDA | A | done |
| 11 | Field catalogue / data dictionary (`FLDS`) | `FLDS [busca]`: 124 fields (price, proceeds, returns, risk, fundamentals, multiples, portfolio, BR/US macro, Focus) with unit, freq, markets, source, basis (source/computed/third-party) and the function that shows each; macro read from the owning catalogues | A | done |
| 12 | Worksheets / watchlists | `W`: named lists (picker, New/Rename/Delete, `W @NAME` per panel; main list keeps `pbb.watch`), refresh 5/15/30/60 s, last price and change flash green/red when they move | A | done |
| 13 | Economic statistics by country (`ECST`) | `ECON` (alias ECST): BR ≈30 SGS, US via FRED, any country/aggregate = IMF WEO (projections flagged); search over BCB open-data (SGS), Ipeadata, FRED; `SERIES IPEA:`/`IMF:`. Vintages: see `VINT` (2026-10-28) | C | done |
| 14 | Document viewer with "as filed" stamp | DOCS `ver`, CN and NEWS Docs open CVM/SEC filings inside the panel: worker fetches (CVM/SEC hosts only), stores by SHA-256, serves PDF or sandboxed HTML; stamp shows source, filing date, period, version, fetch time, hash, size and flags a file the source changed later; Re-check and open-at-source | A | done |
| 15 | Detachable panel windows | ⧉ pops a panel into its own window (Tauri WebviewWindow; pop-up in the browser) with its own state; colour groups link across windows (BroadcastChannel); slot shows "Bring back", closing the window returns the panel. Plus: function picker on the panel title and drag-to-resize gaps (sizes per layout, double-click resets) | A | done |
| 16 | Chart drawing tools (user request): trend/horizontal/vertical lines, rectangle, text, Fibonacci; saved per ticker | none | A | done |

## P0 — done

Command bar + autocomplete + tails · sticky security per panel · 4 panels · colour-linked groups · numbered
menus / keyboard navigation · HELP · LAST · export (CSV, TSV copy) · country rates monitor (MACRO BR/US) ·
security description (DESC) · daily chart · filings browser (DOCS/CN) · statements as filed (FIN) ·
screening (SCREEN) · DU/252 bond pricing (BOND) · manual ledger and positions (LEDGER/PORT).

## P1/P2 in progress elsewhere

| Feature | Owner | Status |
|---|---|---|
| Options chains / pricing (`OPT`/`OMON`, Black-Scholes DU/252, IV, multi-leg) | B | done |
| Fund research — FIIs (`FII`, `FIIS`) + FI-Infra/FIAGRO/FIDC/FIP (`FUNDS`, `FUND`/`FUNDO`) | B | done |
| Ownership — insiders (`INS`/`PHDC`) | B | done |
| Futures (`FUT`/`CT`: DI1 curve, DOL, WIN, …) | B | done |
| Tesouro Direto list + bond validation + VNA (P0 #6) | B | done |
| Economic calendar (`ECO`/`WECO`, blueprint row 143): IBGE/BCB/Focus + US releases with times | C (2026-10-28) | done — `CAL` (alias WECO): IBGE calendar API, Copom from the yearly BCB Comunicado (18:30/08:00 BRT), Focus weekly, FRED release dates at agency times (ET, DST-aware), FOMC from federalreserve.gov; prior/actual from SGS/FRED, Focus consensus |
| Sovereign yields and curves (`WB`/`GC`/`IYC`/`YCRV`, rows 116 + 150): UST, ECB, DI1/Tesouro curves by date | C (2026-10-28) | done — `CURVE` (GC/YCRV/IYC): BR = DI1 (Δ bp, forwards) + TD prefixados (spread vs DI) + IPCA+ + implied inflation (none beyond last DI1); US = Treasury nominal/TIPS/breakeven, Δ 1D/1W/1M/1Y; EU = ECB AAA or all. `YIELDS` (WB): 2y/10y US, EU, JP (MoF), UK (BoE), BR (DI1) |
| Macro workbench transformations (`ECWB`, row 146): YoY/MoM/diff/MA/rebase/spread on SERIES | C (2026-10-28) | done — `CALC` (alias ECWB): safe expression parser over any SERIES id (+ − × ÷ ^, YOY MOM DIFF LAG MA ACC ANN LOG REBASE), frequency alignment on the lower one; presets. Vintages: `VINT` (ALFRED for US, local capture for BR) |
| World equity indices monitor (`WEI`, row 111) | A (2026-10-28) | done — `WEI` (alias IMAP): 36 instruments in 8 groups (BR, Americas, Europe, Asia-Pac, rates/VIX, FX, commodities, BTC), %1D/%1M/%YTD/%1Y + 60d spark, brapi |
| Movers / most active (`MOST`, row 112) | A (2026-10-28) | done — `MOST` (MOV/MRR): gainers/losers/most traded among liquid B3 stocks, FII/ETF, BDRs (or Ibovespa only) and crypto top 100 |
| Custom monitor builder — W columns from FLDS (row 106) | A (2026-10-28) | done — W "Colunas": up to 14 columns per list from price fields + COMP fundamentals/consensus, sector, market cap, traded value |
| Risk: VaR/ES, beta, drawdown, stress (`RISK`, row 166) + Brinson attribution (`ATTR`, row 165) | A-sub1 (2026-10-28) | done — historical/parametric VaR+ES, risk contributions, stress windows/shocks; Brinson–Fachler by sector vs rebuilt Ibovespa (Cariño-linked). PERF fixed: plain closes (no double-counted dividends), splits restate trades |
| Holders 13F/CVM (`HDS`, row 128), index members (`MEMB`, row 113), WACC/ERP (`WACC`, row 138) | A-sub2 (2026-10-28) | done — HDS: CVM FRE holders/free float (BR), SEC 13D/13G ≥5% (US; full 13F not free); MEMB: B3 theoretical portfolios; WACC: CAPM from DI1/NTN-B or UST, BETA, editable ERP/CRP/Kd/tax, nominal+real |
| Material-fact / 8-K alerts monitor (`ALRT`, row 179) | A-sub3 (2026-10-28) | done — `ALRT` (CM): CVM IPE + SEC filings for the W lists, no flood on first run, read flags, status-bar badge; CVM open data lags days |

C's files: `fx.py`, `focus.py`, `ecst.py`, `econcal.py`, `curves.py`, `calc.py`, `kvcache.py`,
`sources/{bcb_olinda,ecb,ibge,bcb_site,fed,ust,jgb_boe}.py`, `tests/test_{fx,focus,ecst,econcal,curves,calc}.py`,
`functions/macro.ts` and the `table.grid.mx` block at the end of `styles.css`. C also touched `sources/bcb.py` (catalogue,
`meta()`, the SGS cache now records the window fetched), `app.py` (`_series` dispatch, series route regex, route list),
`functions/index.ts` (import) and two help/note texts in `charts.ts` (SERIES usage, MACRO note).

B's files: `options.py`, `futures.py`, `tesouro.py`, `bonds.py`, `fii.py`, `insiders.py`,
`sources/brapi_{options,futures,tesouro,fii,insiders}.py`, matching `tests/test_*.py`, and
`functions/{options,futures,tesouro,fii,insiders}.ts`. B will also touch `app.py` (route lists only),
`functions/index.ts` (imports) and `analytics.ts` (BOND auto-fills VNA from `/api/vna`) after re-reading from disk.

## P2 — claimed 2026-10-28 (A + sub-agents; each sub-agent creates only new files, A wires them in)

| Item (blueprint row) | Owner | Status |
|---|---|---|
| Resizable columns in every table (user request) | A | done — drag the header edge (saved per table layout), double-click resets; the last column fills spare width; COMP/FII aggregate rows moved into the table footer |
| Commodities monitor (115), policy-rate path WIRP (117), swap rates (156), central-bank resources (147) | A-sub4 | done — `GLCO` (NRG/CMDTY), `WIRP` BR (DI1 vs Copom calendar) / US (FFIP: EFFR + FOMC), `SWAP` (B3 DI×pré + UST/SOFR), `CENB` (Copom/FOMC statements, minutes, calendar; BCB/Fed docs in the viewer) |
| Portfolio optimiser (167), backtesting with costs/FX (174), factor research (173), fundamental back-test (168) | A-sub5 | done — `PORTOPT` (min-var, max-Sharpe, risk parity, frontier, Ledoit–Wolf), `BTST` (EW/MINVAR/MAXSHARPE/RP/DY/MOM, costs, PTAX, CDI/Ibov), `FACT` (MOM/LOWVOL/SMB/MKT + LEDGER exposures). Survivorship bias stated; no value factor (no point-in-time share counts) |
| Option back-test (159), implied-vol history (160), short interest / lending (129), related securities RELS (131), debentures/CRI/CRA (152) | A-sub6 | done — `OBT` (model-priced; no free option-quote history), `HIVG` (Cboe vol indices + daily B3 ATM-IV snapshots), `SI` (B3 lending, FINRA), `RELS` (classes, ADRs, BDRs, debentures), `DEB` (SND + ANBIMA + B3 trades; no free ratings/CRI-CRA terms) |
| Price/news alerts (108), query language over cache (172), full-text search (182), reproducible exports (176), programmatic API docs (188) | A-sub7 | done — `SALT` (price/news rules, 60 s poller, status badge), `QL` (read-only SQL over the cache), `NSE` (full-text search), `SNAP` (panel snapshots with source/as-of/build), `APIDOC` (introspected route reference) |
| Aircraft map (185), vessel map (184) | A-sub8 | done — `AIR` (adsb.lol, 500 req/day paced; watchlist + trails; OpenSky only with written permission per its terms), `SHIP` (AISStream WebSocket, BR ports; needs `AISSTREAM_API_KEY`) |
| Already covered: intraday chart (122 → CHART 1m–90m), options monitor (158 → OPT/OMON), notebook (171 → NB) | — | done |
| Remote long jobs (175): cloud compute does not fit a local desktop app | — | won't do |

## P3 + AI — claimed 2026-10-28 (A + sub-agents 9–11)

| Item | Owner | Status |
|---|---|---|
| AI in the terminal (ASKB-style assistant on the user's Anthropic key) | A | done — `ASK` (tools over the read-only API + QL, sources and dates, suggested screens, workflow shortcuts, portfolio opt-in, daily US$ ceiling); NEWS ✦ brief; QL ✦ plain-language SQL |
| Summaries of PDF filings (P3) | A | done — DOCS viewer ✦ Resumo IA / ✦ Perguntar: PDF/HTML documents with page citations that jump the viewer, cached per document |
| Data revision history / vintages (P3) | A-sub10 | done — `VINT`: ALFRED for FRED series, local capture for SGS/Ipeadata/IMF from first use |
| Excel formulas (P3) | A-sub9 | done — `XL`: `/api/xl/bdp|bdh|bds|flds` (67 fields; text/CSV for WEBSERVICE, Power Query), `excel/PersonalBB.bas` with PBDP/PBDH/PBDS (VBA import not yet tried in Excel) |
| Paid but inexpensive data sources for the gaps | A-sub11 | done — `docs/paid-data-sources.md` (best bundle: brapi Pro already covers B3 option history/IV; EODHD Fundamentals ~US$ 50/month for estimates, international fundamentals, calendars) |
| Cleanup: README, one HTTP helper in net.py (request_json/post_json/open_stream) | A | done |
| Chart: VS Base 100 / Preço, Bloomberg-style toolbar (periods, bar size, Chart Content, tool icons, cog), stats box only in Track, dotted grid, signed legend; app icon | A | done |
| Tables: drag a header to reorder columns (saved per table; right-click restores) | A | done |


## Equity research + quant gaps — claimed 2026-10-28 (A + sub-agents 12–15)

| Item | Owner | Status |
|---|---|---|
| Valuation model `DCF` (FCFF, scenarios, sensitivity, reverse DCF; DDM/residual income for banks) | A-sub12 | done — CVM/SEC history with DT_RECEB, LTM base, editable drivers, Gordon/exit terminal, bear/base/bull, WACC×g and WACC×exit grids, reverse DCF, residual income + DDM for banks, versioned saved cases |
| Results calendar `ERN` + event study `EVTS` | A-sub13 | done — official dates parsed from CVM calendar PDFs (stdlib; AI only as a fallback), estimated dates, past releases with reaction; Finnhub for US. EVTS: market model, CAR windows, t / Patell / BMP / sign tests |
| Point-in-time share counts, universe as of a date (with delisted), value factor in FACT/BTST | A-sub14 | done — `pitshares` (composição do capital + FRE), PIT universe with coverage report, VALUE and EP factors, PIT mode in FACT/BTST. Delisted prices need COTAHIST imports |
| `OBT` on real B3 option premiums (brapi Pro history) + Python client for notebooks | A-sub15 | done — market mode (98% of PETR4 legs from real trades, B3 fees), model fallback; `notebooks/pbb.py` client |

## Installer and accounts — 2026-10-28 (A)

| Item | Owner | Status |
|---|---|---|
| Accounts: Supabase project `personalbb` (sa-east-1, free), private `pbb` schema, `pbb_*` RPCs (bcrypt keys, per-device session tokens, 8-failure lockout, device limit, admin functions) | A | done |
| Sign-in screen (first run creates the administrator), user menu with Sair, `USERS` admin | A | done |
| Windows installer: embedded Python 3.13.17, NSIS with custom art, PT-BR/EN, `scripts/package.ps1` | A | done — `PersonalBB_0.1.0_x64-setup.exe` (11.7 MB), unsigned |


## UI references 2026-10-29 (session D "ui-refs"; sub-agents D-sub1…7 own only new files, D wires them in)

| Item | Owner | Status |
|---|---|---|
| W: rename the main list ("Principal") without breaking saved lists/panels | D-sub1 | done — inline orange field (Renomear/Nova); display name `pbb.watch.name` (storage key and id PRINCIPAL unchanged); `@PRINCIPAL`, the display name and old names (`pbb.lists.renamed`) all resolve in W/ERN/CGRID; per-list settings move with the list |
| W monitor groups (Top/Bottom N + Average rows), tick arrows, in-cell %chg bars, ex-dividend flag, volume glyph | D-sub1 | done — 'Grupos' 5/10/20 with IBOV root row; d/xd flags (B3 session calendar), same-source rvol glyph, tick arrows, %1D bars |
| `GMM` Global Macro Movers (indices, sovereign yields in bp, commodities, FX, crypto; no free CDS) | D-sub2 | done — bonds 1D only between consecutive sessions (DI1/Tesouro/JGB), CDS column = Cripto |
| `CURVE BR` / `YIELDS` (BR, JP) 1D only between consecutive sessions | D-curve-fix (2026-10-29) | done: DI1 Δ bp blank unless measured from the B3 session right before (gmm.di_ok); missing previous bars backfilled from contract history, 12 per call; YIELDS BR Δ on the vertices that have it (as GMM); JP merges MoF's historical last date on a month's first business day; CURVE BR shows a note when Δs are blank |
| `CLOCK` International clock + weather (Open-Meteo, keyless) | D-sub3 | done — row/stack layouts, up to 12 cities, °C/°F |
| `CGRID` chart grid of a list / index members + `SEAS` seasonality chart | D-sub4 | done — /api/prices `?years=N` trims (macro ids keep their base-100 origin) |
| `MMAP` market map sunburst (B3 by sector, world by region) | D-sub5 | done — MEMB weights, B3 sectors/subsectors, stale-batch fallback |
| Custom window title bar (Tauri `decorations: false`, own min/max/close) | D-sub6 | done — 36 px (user asked smaller than the 50 px reference); native behaviour not yet tried in the installed app |
| ASK visual rework (ASKB home + thread layout) | D-sub7 | done — nav, home, thread, [Tn] source chips, Optimize, attach; not yet run against the real model |
| CHART/CGRID/SERIES YTD 'Invalid time value' (cutoff treated YTD as a day period) | D | done |
| WIRP: DI1 contracts link to `FUT <contract>` | D | done |
| GMM 360: 1D/1M/YTD/1Y, sparklines, 'Ações e temas' column, 8 tiles, Oficial/Perp 24/7 (Hyperliquid, keyless; synthetic 24/7 contracts labelled as such) | D (workflow) | done |
| Chart annotate: arrow tool; double-click edits a text label | D | done |
| Themes: `navy` (Marinho, replaced slate; black backgrounds) and `dark` (Escuro: black/greys/white, light-blue highlights) | D (workflows) | done |
| FONTS: per-role fonts (default text, headers, numbers, command line & fields, fixed); chart axes follow numbers | D (workflow) | done |
| Panels as free windows (drag, resize from every edge/corner, overlap, stacking order) with optional Windows-style snapping: halves/quarters at the desktop's sides and corners, Shift = beside a snapped panel, snapped windows re-arrange together, Snap Assist, `:snap on\|off`, `LAYOUT CASCADE` (user request 2026-11-01) | A | done — tiled-era saves load with the panels exactly where they were; snapping is off by default |

## Analysis round 2026-11-02 (docs/analise-e-roadmap-2026-11.md)

| Item | Status |
|---|---|
| Accounts v2: passwords, activation keys with licence days, renewal, admin keys/events/release (`docs/auth-v2.md`) | done — migration applied to production as `20261102180357_pbb_auth_v2` |
| Worker core: route registry, HTTP pool, schema versions, upload spooling, cross-site guard, backups | done |
| Network: single-flight, retries, circuit breaker, quota counter, cache size limit (`cachegc`) | done |
| Ops: test isolation, CI, nightly canary, log rotation, `/api/diag`, update banner, optional signing | done (no certificate yet) |
| Frontend: lazy-loaded functions (boot JS −70%), api timeouts/dedupe, auto-registration, budget, smoke test | done |
| UX: W fixes, first-run assistant, workspace recipes, next steps, notifications, colour-blind palette | done |
| Encrypted settings sync | done |
| `DVDCAL`, `SETOR`, `TEAR` | done |
| CVM funds `FHLD`/`FFLOW`/`FIIM`, IPE `RATG`/`TRNS`, `NEFIN`, `ALT`/`NOWC`/`TERMP` | done — layouts not verified against live sources |
| Stage 5 final review (statistics, P&L, narrow panels) | done |
| ASK/QL/document viewer: account data never reachable, XML sandboxed | done |
| B3 order execution from the panels | researched (`docs/pesquisa-execucao-ordens/`), waiting for a decision |


## KRNS AI add-on — claimed 2026-11-06 (session "krns-ai", started by the top session)

| Item | Owner | Status |
|---|---|---|
| `KRNS` (KRNS AI): logistics map (IMF PortWatch ports/port calls by vessel type, China→US lane, AIS when keyed), per-country macro cycle (CYCL), policy-maker NLP listener (Fed/ECB/Copom, lexicon + optional AI), topic news, trends; opens in its own panel tab, Terminal Classic orange look | krns-ai | done — `functions/krns.ts|css`, worker `krns.py` (`/api/krns/*`), `tests/test_krns.py`; FnDef.ownTab (panels.ts); CYCL quadrant height capped (cycles.css). Not run: the paid AI reading against the real API |
| `REIA` (KRNS AI family, own panel/tab): hypothesis → HYPO spec by AI (on click) → event study; ready-made examples run without AI | krns-ai | done — `functions/reia.ts` (+ `addon.css`, `addonkit.ts`); reuses `/api/hypo/parse|run`. AI translation not run against the real API |
| `ERA` (KRNS AI family, own panel/tab): portfolios by the OECD CLI phase known at the time, per-phase behaviour, max-Sharpe per phase, walk-forward back-test vs static/EW/CDI | krns-ai | done — `functions/era.ts`, worker `era.py` (`/api/era`, optimiser.py solvers + quantdata), `tests/test_era.py` |


## FinceptTerminal connector port — claimed 2026-11-09 (session "fincept-port"; sub-agents F-sub1…4 own only new files)

| Item | Owner | Status |
|---|---|---|
| Global macro SERIES prefixes: World Bank `WB:`, DBnomics `DBN:` (IMF/OECD/Eurostat/BIS/ILO… mirrors) | F-sub1 | done — 6 WB + 4 DBN examples live; DBN case restored via /providers + dataset search; `-` ids not usable in CALC (`dbnomics.calc_id`) |
| SDMX statistical agencies: Eurostat `ESTAT:`, OECD `OECD:`, BIS `BIS:` (incl. policy rates) | F-sub2 | done — `sources/sdmx.py` (SDMX-JSON + JSON-stat); 18 examples live; OECD paced 3 s (≈20/min limit) |
| US agencies: BLS `BLS:`, BEA `BEA:` (key), EIA `EIA:` (key), Treasury FiscalData `FISCAL:`, CFTC COT `CFTC:` | F-sub3 | done — BLS/FISCAL/CFTC live (CFTC `report()` ready for a COT screen); BEA unit-tested only (no key); EIA partly live via DEMO_KEY |
| Markets: Kraken (3rd crypto venue), Yahoo Finance chart (`.YF` ids, `YF:` series, US fallback), Polygon (US daily, key) | F-sub4 | done — Kraken in crypto venue order (720-day limit); `.YF` market + `YF:` (escapes IDX_ → ^, _ → =); US fallback Tiingo → Polygon → Yahoo |
| Wiring: `globalseries.py` registry → SERIES/ECON/CALC, SOURCES entries + tests, markets fallback, help texts; `docs/fincept-review.md` | Yahoo symbols with no `.YF` typed (user request 2026-11-09): `SAP.DE`, `7203.T`, `EURUSD=X` open from Yahoo (64 exchange suffixes, UI and worker lists checked equal by a test); `PETR4.SA` → native B3; bare `^…` stays on brapi (`^N225 YF` for Yahoo); headers `SAP.DE Equity`; search chips show the exchange | fincept-port | done |
| fincept-port | done — `/api/series-catalogue`; SOURCES region MACRO; command line `<sym> YF`; 45 keyless examples live through a worker; follow-ups in `docs/fincept-review.md` §2–4 |



## FactSet (Overview Report Builder, memory only) — claimed 2026-11-09 (session "factset")

Only `/financial-highlights` is entitled on the user's key (IBMEC_MAIN, individual seat; the other five endpoints
return 403). Licence rule: FactSet data is never persisted — no kv/sqlite/file cache, no AI tools, no exports, no sync.

| Item | Owner | Status |
|---|---|---|
| `factset.py` client (memory-only cache, no-store responses, `/api/factset/*` blocked for ASK) + SOURCES entry + tests | factset | done — `factset.py` (`/api/factset/` status, fh, consensus, forward), `tests/test_factset.py`; FACTSET_ names local-only (vault.LOCAL_ONLY); live-checked PETR4/VALE3/AAPL.US; no FactSet bytes in the test state |
| `FH` panel: FactSet financial highlights (actuals + consensus estimates) | factset | done — `functions/factset.ts` + `.css` + `factsetkit.ts` (FA grid, estimates in --bb-cyan); no exporter (no CSV/SNAP) |
| COMP forward multiples (P/E FY1/FY2, EV/EBITDA FY1, DY FY1) merged in the browser | factset | done — + EV/Revenue FY1, EPS growth; peer median/mean/premium; export unchanged (brapi columns only) |
| EST consensus beside own estimates; DCF "seed from consensus" button | factset | done — EST matrix + Consensus/Yours-vs columns; DCF seed moves an LTM base to FY and matches fiscal year-ends exactly (banks: only when the balance ends on the FY end) |
| FH as an FA-style screen (tabs 1–5, Actuals/Estimates pickers, 11 Values / 12 YoY %, chart per line); W columns `fs_*` (P/E, EPS, DY, DPS, revenue, EBITDA, net income FY1/FY2) and a DES box 16) Consenso FactSet | factset | done — W merges FactSet in the browser (10-min page memory), export/SNAP skip `fs_*`; forward cap 60 tickers |

## Bug batch (user screenshots) — claimed 2026-11-09 (side session of the FactSet session)

| Item | Owner | Status |
|---|---|---|
| NEWS translation follows UI language (pt↔en) + toggle on/off bugs | bugfix-4 | done — prefs split into `translate` and `rate` (old `ai`/`original` migrated); turning either off now hides cached translations/scores at once; run pinned to one language |
| NEWS "Rel." sort works without translation | bugfix-4 | done — sort always available: AI score when rating is on, then alerts / outlets / tickers (`storyWeight`), then time |
| CHART volume bars render dim/grey | bugfix-4 | done — `volumePoints`: per-bar `--chart-volume-up/-down` (vs previous close), daily + intraday |
| Non-US (`.AX` etc.) chart history sent to Tiingo → HTTP 404 | bugfix-4 | done — intraday: YF market → `yahoo.intraday`; US Tiingo → Yahoo on failure; `tests/test_intraday_routing.py` |


## Fincept round 2 — claimed 2026-11-09 (session "fincept-port"; sub-agents G-sub1…8 own only new files unless listed)

| Item | Owner | Status |
|---|---|---|
| `PRED` prediction markets (Kalshi + Polymarket, read-only) | G-sub1 | done — `predmkt.py`, `/api/pred/fomc|copom|cpi` ready for WIRP/CAL |
| `DEFI` DeFiLlama TVL/stablecoins/yields/fees + crypto Fear & Greed | G-sub2 | done — bridges/categories are DefiLlama Pro (402), not shown; `/api/defi/fng` for CRYPTO/GMM |
| `BRDTH` B3 market breadth from our own prices | G-sub3 | done — 4 brapi requests per refresh (IBOV); survivorship (today's members) stated |
| `PLAN` goal/retirement Monte Carlo on the LEDGER; `CIX` custom basket indices | G-sub4 | done — `NAME.CIX` security ids + `CIX:` series (markets/totalreturn/globalseries wired) |
| `MNA` M&A deal scanner (EDGAR full-text + 8-K items, CVM IPE keywords) | G-sub5 | done — US values parsed incrementally; US status can mis-group repeat sellers |
| CAL + ForexFactory and TradingView calendars (edits econcal.py and CAL in macro.ts); `GEQS` TradingView global screener | G-sub6 | done — `CAL GLOBAL|EU|JP…`, `OFICIAL` turns feeds off |
| `ALGO` LEAN-compatible strategy engine (port of Fincept's engine) + strategy catalogue | G-sub7 | done — own daily engine (Fincept's was mostly stubs); 126 of 417 algorithms run; child-process jobs |
| Library-wrapper ports, stdlib: `FCST` forecasting; PORTOPT HRP / Black–Litterman / CVaR; PERF statistics tab (edits optimiser.py, quant.ts PORTOPT, perf.ts, performance.py) | G-sub8 | done |
| Shared `perfstats.py` (QuantStats metric set) + wiring | fincept-port | done — all 11 screens checked on the isolated 1425/18105 instance |
| ALGO data hook-up: fundamentals (CVM/SEC), coarse/fine universes (MEMB + PIT universe), B3 options (brapi Pro chains) → re-classify the catalogue | G-sub7 (2026-11-09); cold-cache fix: fincept-port (2026-11-09) | done — data loading no longer counts against the 300 s limit (`lean/iotime.py` TimedProvider; own cap `PERSONALBB_ALGO_DATA_LIMIT` 1800 s; child heartbeat → parent watchdog; ALGO shows what is loading). Cold cache, all 5 runnable fundamentals strategies complete (Greenblatt 361 s, 350 s of it downloads); `tests/test_algo_iotime.py`. Not run live: B3 fundamentals on a cold CVM cache |


## OpenBB port — planned 2026-11-09 (unclaimed; plan in `docs/openbb-implementation-plan.md`, evidence in `docs/openbb-review.md`)

Decision 2026-11-09 (user): third-party Python libraries are allowed (pydantic, numpy, pandas, scipy, statsmodels,
matplotlib), bundled in the installer's wheelhouse, detected at run time and installed only after a prompt (CLAUDE.md §3). Until OB-0.2 lands the worker is still stdlib-only. Claim an item (owner +
date) before starting.

| Id | Item | Owner | Status |
|---|---|---|---|
| OB-0.1 | Spike: pip-from-wheel + numpy/pandas/pydantic under the embedded Python 3.13, real sizes (sandbox dirs only) | w5-packs (2026-11-10) | done — `docs/packs-spike-ob01.md`: pip from its wheel works under the embedded 3.13.17 (`-I`), DLLs load, Agg PNG ok; wheelhouse 97.2 MB (schema 2.8, analysis 72.8, plots 19.6), installer ≈ 110 MB (< 150 MB threshold); statsmodels 0.15 pulls formulaic/narwhals/interface-meta/wrapt |
| OB-0.2–0.7 | Packs: `packs.py`, routes + install card + SOURCES section, wheelhouse in the installer, CI/sandbox/guards, `docs/dependencies.md` | w5-packs (2026-11-10) | done — packs.py (detect → confirm → install from the hash-locked wheelhouse or, after a 2nd confirmation, PyPI; pip run from its hashed wheel with --isolated/--require-hashes/--no-deps; subprocess import check, atomic swap with rollback, cross-process lock, timeouts, scrubbed env; PackMissing → 424), sidecar/packs/packs.json + packs.lock (scripts/lock_packs.py cross-checks every hash with PyPI), GET /api/packs (NEVER) + POST install/remove, FnDef.needs + install card (packs.ts) + SOURCES → Packs, scripts/build-wheelhouse.ps1 (exact lock, licences incl. bundled DLL/font notices) + package.ps1 (wheelhouse via merged --config, re-verified after the build; -NoPacks ships pip only), CI no-packs guard + Windows packs job (needs a non-[skip ci] run), AST guard against third-party imports at module level (static + dynamic) and a blocked-import boot test, PERSONALBB_PACKS_DIR in _isolation/pbb_sandbox (dev/test default PersonalBB-Dev\packs, guard_profile refuses the real folder), scripts/test_with_packs.py (suite under the embedded 3.13 with packs), dev.ps1 packs, docs/packs.md + dependencies.md. Real installer 113.5 MB (108.3 MiB; was 14.1). Adversarial review (packaging/supply chain): 2 high + 5 medium + low findings fixed |
| OB-1.1–1.8 | COT screen, Fama-French, NY Fed markets, auctions, range-based vol, Hurst + normality, Cboe chains/VX, EIA/USDA/nowcast/FINRA ATS | — | planned |
| OB-2.1–2.3 | SEC pack: rate limiter + log redaction, Form 4 → INS, 13F holders | backlog-check (2026-11-10) | done (4817c9b + 64de16b + b223719) — net._throttle on the patchable monotonic clock, SEC 0.11 s (~9 req/s, per process); redaction.py (leaf; diag uses it), log_message / cached_file meta / invalid-URL errors masked; INS for `.US` from SEC Form 4 (P/S trades, owner names, roles, 4/A replacement, other-issuer filings dropped, share classes not summed, partial on a failed document); HDSI: 13F holders + manager portfolios from the SEC data sets (download only on POST /api/13f/build, ~100 MB per quarter; own sqlite in DATA_DIR, f13_* tables; ticker→CUSIP from fails-to-deliver files; options apart, amendments, units by filing date); "13F not free" notes fixed. Live: AAPL.US 54 Form 4 / 145 rows; 13F AAPL 6,116 holders, BlackRock 12.5%. Adversarial review: 18 findings fixed. Open: README counts, a canary for the 13F/FTD listing pages, a boot-time sweep of stale 13F build files |
| OB-2.4 | N-PORT / N-MFP look-through ("which ETFs hold X") | — | planned (after 2.3, now done) |
| OB-3.1–3.6 | ~20 chart studies + registry, technical screen + signals, `REG` (needs packs), PAIR upgrades, factor risk | — | planned |
| OB-4.1–4.3 | MCP exposure, route catalogue, stdio MCP server | backlog-check (2026-11-10) | done (4817c9b + 64de16b + b223719) — mcp.py: /api/mcp/catalogue (185 public routes, 14 categories, 20 pinned tools), /api/mcp/get (ai.api_get with allow_portfolio=False; FactSet and /api/mcp denied after decoding; OS errors not reported as policy refusals), /api/mcp/log (no query values; launch command of this computer); 60/min + 2000/day caps; all NEVER for ASK. mcp_server.py + scripts/pbb_mcp.py: stdio JSON-RPC, stdlib only (never imports config), 24 read-only tools, resources catalogue/fields, 4 prompts, untrusted-data header; MCP panel with real-path snippets; docs/mcp.md. Live: Claude-style session against a test worker (ledger, FactSet, %66actset and OBT market refused). 4.2 is the light version (no typed units/chartType yet) |
| OB-4.0, 4.4–4.7 | UI↔worker token (waits for a user decision: a required token breaks Excel WEBSERVICE formulas and the notebook client; the MCP bridge already sends PERSONALBB_TOKEN when set), routines + recipes, link channels, connector contract tests, matplotlib chart images (`plots` pack) | — | planned |
| OB-5.1–5.7 | ASK: follow-up chips, feedback, `show_chart`, save-as-workflow, screen awareness, external MCP tools, PDF highlight | — | planned |

## Consolidation stage 1 (C00–C06, audit `../auditoria-2026-11-09/AUDITORIA_E_PLANO.md`) — claimed 2026-11-09 (session "consolidation"; sub-agents K-C01…K-C05 own only the files listed in their brief, the lead integrates shared files)

Goal: gate G1, an identified candidate with all checks green. New feature work should wait for G1 (audit §1).

| Id | Item | Owner | Status |
|---|---|---|---|
| C00 | Baseline: work already integrated in `e15cfc8`; inventory of what is still open | consolidation | done — only the ALGO data hook-up (G-sub7) was still open elsewhere; untracked `docs/.tmp_check.md` is not ours |
| C01 | Dev/test/native isolation | K-C01 | done (`f35990a`) — slots 1431-1432/18111-18112, agents 1440-1459/18140-18159, `PERSONALBB_PROFILE=dev/test` refuses the real folder before mkdir, data dir `PersonalBB-Dev\data\shared`, state id = folder + path hash, `dev.ps1 env` |
| C02 | ASK exposure policy | K-C02 + consolidation | done (`ab41ea5` + G1 fix) — `ai_exposure.py` default-deny allow-list for routes, tables and kv; universe/design caches (anom, era, pairscan, rrg, hypo, rbt) personal; OBT mode=market refused |
| C03 | Restore over a corrupt target | K-C03 | done (`3123174`) — runbook `docs/recovery.md` |
| C04 | BTST test failure | K-C04 | done (`f93e3e8`) — the test was wrong (calendar days, real clock), engine follows `docs/backtest-eligibility.md` |
| C05 | Boot JS under budget | K-C05 | done (`8589078`) — 454.8 KB / 170.5 KB gz vs limit 553.6 / 207.0, budget.json unchanged, builds reproducible |
| C06 | Full check round on the candidate | consolidation | done — Python 3.12 and embedded 3.13.17: 2259 tests OK (1 skip: pandas pack); tsc, 6 UI entries, build, budget, cargo check/test/clippy pass; 5 critical flows smoked on 1442/18142 — **G1 reached, awaiting the user's acceptance** |

User decisions at G1 (2026-11-10):
- C07 (DCF with asof): **fully historical by default** — every input (rates, beta, capital structure, price, statements) as of the asof date; a missing one asks for an assumption or returns incomplete coverage. A hybrid mode exists only as an explicit opt-in, marked in the result with the date and source of each non-historical input; a current value never enters a historical valuation silently.
- ASK: keep the default-deny policy of C02; personal data (portfolio, watch-list derived IV, saved cases…) is read once the user turns on "Permitir acesso à carteira" in ASK → Ajustes. OBT mode=market stays refused for the assistant (paid calls).
- dev download cache stays separate from the installed app (C01); boot JS budget re-baselined (f83bdc8); BTST eligibility rules kept, unification is an open item.

Follow-ups found during stage 1 (unclaimed; stage 2 items are C07–C12 of the audit plan):

| Item | Source | Status |
|---|---|---|
| CALC `10Y` chip and `CALC <expr> 10Y` fail with 'sobra na expressão: 10' (macro.ts uses charts.PERIODS, which lacks 10Y) | C06 smoke | done (small-wins, 2026-11-10) — CALC's own period list (`functions/calcperiod.ts`, `splitCalcTails`) instead of charts.PERIODS; `tests/calcperiod.test.ts`; smoke on 1446/18146: 10Y chip, `CALC <expr> 10Y`, 1Y/5Y/MAX and CHART periods OK |
| Saved DCF case stores no price date / filing `available_at` / asof: reopening recomputes on current data (feeds C07) | C06 smoke | done (`4817c9b`, C07) — case_record stores asof, mode, coverage, inputs, price_date, filings and restore; a case saved without asof still recomputes on today's data (documented approximation) |
| Dev-facing texts still name 18100 (boot.ts splash and port_in_use, api.ts offline message, tools.ts API reference) | C01 review | done (small-wins, 2026-11-10) — `api.ts` `INSTALLED_WORKER_PORT` + `workerAddr()` (empty in dev/test, which reach the worker through the Vite proxy); boot splash/port_in_use, offline message and APIDOC help no longer hard-code 18100 |
| `sidecar/canary.py`, `apps/desktop/tests/smoke.mjs`, `test_worker.py` set temp dirs but not `PERSONALBB_PROFILE=test` (second line of defence) | C06 integration | done (small-wins, 2026-11-10) — PROFILE=test set next to the temp dirs in all three; canary.py and smoke.mjs not run (network / ports) |
| BTST: one eligibility rule for screens (DY, MOM, VALUE, EP: first close >= 365 calendar days before R) and optimised methods (floor(0.8 x lookback x 252/365) own sessions, checked on rebalance days) — today both coexist as documented in docs/backtest-eligibility.md; user decided 2026-11-10 to keep them for now | C04 / user | open |
| BTST: MAXSHARPE `ArithmeticError` from the optimiser fails the whole request instead of falling back to EW | C04 review | done (small-wins, 2026-11-10; Opus quant review) — solver failure or MAXSHARPE with no excess return over the window's CDI → equal weight of the eligible set for that period (rule 7 of docs/backtest-eligibility.md); flat assets (sample σ² < 1e-4 × median, before shrinkage) dropped from that rebalance (rule 6); row `fallback`/`dropped`, notes, `metrics.fallback_share`, bias line > 25%, BTST column + chip; ZeroDivisionError/OverflowError still propagate; rf-window look-ahead test |
| ASK: `json_each`/`json_tree` refused by the authorizer (fail closed; usability); `/api/news` shows news_source_state flags; geqs ad-hoc scan rows sit in a public kv row | C02/C06 review | open, low |
| `aidocs.nl_sql` schema prompt still lists never-class table names | C02 review | done (small-wins, 2026-11-10; Opus privacy review: no leak left) — `sql_schema_text` keeps only `ai_exposure.table_allowed` tables (personal only with the opt-in); never-class and unclassified tables/views/FTS absent from the whole request; `tests/test_aidocs_schema.py` |
| `smoke.mjs` defaults to ports 18206/1436, outside the agent ranges 1440-1459/18140-18159; `test_worker.py` does not import `_isolation` first | small-wins checklist | done (small-wins-2, 2026-11-10) — smoke defaults 1459/18159 with a guard that refuses ports outside the agent ranges (overrides kept, reuse mode unchanged); test_worker imports `_isolation` first. smoke.mjs itself not run |
| ASK: `brapi_opt_capture` is public but records every underlying the user opens in OPT (browsing history, like `ivhist_b3`) → personal? | small-wins privacy review | open, needs a decision |
| nl_sql: warn (`outside_schema`) when the model's SQL reads a personal table while the opt-in is off (QL runs it for the user only; nothing reaches the model) | small-wins privacy review | done (small-wins-2, 2026-11-10; Opus privacy review) — `aidocs.outside_schema`: tables read found by preparing `EXPLAIN` under an authorizer (nothing executed, query_only, temp `kv_public` stand-in, table-valued functions ignored); `outside_schema: [{table, class}]` in the response, never sent to the model; QL shows a PT/EN note |
| `optimiser.risk_parity` stops silently at 20k iterations (practically unreachable); raise `ArithmeticError` so BTST flags it — shared with PORTOPT/CIX | small-wins quant review | done (small-wins-2, 2026-11-10; Opus quant review: 0 false failures in 1,824 random runs) — exit check on risk shares (RP_ACCEPT 1e-9) raises a plain ArithmeticError; per-sweep scale step makes near-singular well-posed inputs converge; budgets normalised. BTST/CIX → EW flagged, PORTOPT omits RP with `rp_error`, ERA RP column `weights: None` + note. Found a hidden case: perfectly anti-correlated CIX members (ill-posed) used to return a silent non-converged answer |
| BTST: cash-like ETFs count as flat assets (σ² < 1e-4 × median) and are dropped from optimised methods — confirm with the user | small-wins | open, needs a decision |
| MNA "SEC: SEC EDGAR: HTTP 500": EFTS full-text search answers intermittent 500s (not retried by net.py); one failure dropped the whole background scan | user screenshot 2026-11-10 | done (backlog-check session, 2026-11-10) — `mna._fts_get` retries EFTS 5xx twice (2 s, 4 s); a failed query no longer drops the others (stored; coverage not advanced, retried after 2 min; message says "falhou em N de 8 consultas"); a document the SEC fails to serve stays pending (round stops after 3); UI drops the doubled "SEC EDGAR:"; 2 tests; live 90-day scan in the sandbox OK. Not run: the installed app (needs a rebuild) |

## Consolidation stage 2 (C07–C12, gate G2) — claimed 2026-11-10 (session "consolidation"; sub-agents K-C07… own only the files in their brief, the lead integrates shared files)

G1 accepted by the user on 2026-11-10. Max three implementation fronts at a time; each task is reviewed independently, then committed and pushed.

| Id | Item | Owner | Status |
|---|---|---|---|
| C07 | Fully historical DCF by default | K-C07 | done (`4817c9b`) — every input as of asof with date/source/basis; gaps or data > 31 days → incomplete, no number; undated BR filings excluded; BR prices as traded; P/B share-unit check; pre-TCJA tax; hybrid only as marked opt-in. docs/dcf-point-in-time.md |
| C08 | Contracts round 1 (prices/total return, macro series) | K-C08 | done (`9384c7e`) — stdlib contracts + generated TS; COTAHIST restated to current shares (`close_raw` = as traded); B3 proceeds read with fresh COTAHIST. docs/contracts.md |
| C11 | DB compatibility | K-C11 | done (`93a661b`) — schema catalogue, application_id + schema_capability, read-only for older workers, damaged files never opened, pre-migration backups, transactional steps. docs/schema-compat.md |
| C08b | Contracts round 2: statements/DCF, portfolio, ASK tools | K-C08b | done (`90867da`) — fin/dcf/wacc/dcf_cases/ledger/perf/perf_stats/risk + in-process ask_sql; point-in-time rules check the data; LEDGER/PERF in BRL at PTAX; MCP contracts (lenient); NaN-safe JSON everywhere |
| C09 | Source inventory and contracts | K-C09 | done (`5a15e6c`) — docs/sources.md generated from `sources_inventory.py`; fixtures, FactSet channel checks, canary alerts; the 2026-11-10 FactSet decisions declared in the inventory. Not validated: delay/rate/revision fields marked *unverified* (provider docs, not live) |
| C10 | Independent financial corpus | K-C10 | done (`fa48da9`) — 55 cases, independent derivations, PIT invariance; found and fixed NYSE Juneteenth before 2022. Open half: validation against live official data |
| C12 | Reproducible manifests | K-C12 | done (`31b87c6`) — build id (git or BUILD.json stamp, -dirty/-unknown), personalbb.manifest/1 on every contracted answer, recipes for TR/TRA/BTST/PERF/RISK, ALGO cache keyed by input hashes, snapshot execution(s) declared by the exporting panel. docs/manifests.md |

Follow-ups from C07/C08/C11 (unclaimed):

| Item | Source | Status |
|---|---|---|
| **G2 check round (2026-11-10, candidate `31b87c6`)**: Python 3531 OK on 3.12 and embedded 3.13; tsc, 15 UI test commands, build (reproducible), boot budget 493/500 KB; Rust compiles and its tests pass (a clean clone needs the CI's TAURI_CONFIG override for the untracked bundled python); the five critical flows smoked on an isolated instance; integration review: G2 criteria met. Caveats for the user: the ASK flow has no manifest; flow 4 temporal proof is metadata-only (no vintage test); a DCF case saved without asof is not point-in-time restorable | consolidation | **G2 accepted by the user (2026-11-11)**, after the privacy fix (`80c313f`, `b91db06`) |
| Fixed in the G2 round: news feed AI ranking no longer spends automatically under PERSONALBB_PROFILE=test (`auto` requests refused unless PERSONALBB_TEST_AI=1); a test subprocess without SYSTEMDRIVE created the stray `%SystemDrive%/` dir; test_manifest_flows guards CONTRACTS ⇔ manifest.FLOWS; DCF/PORT/PERF labels and reasons | G2 | done |
| **G2 privacy blocker (end-to-end privacy review)**: NSE indexed the ALRT log and SEC submissions into its public index, and documents fetched by the viewer (ERN fetches every W-list company's calendar) into public kv/NSE rows — the watch list was readable by ASK/MCP without the opt-in. Fixed in `80c313f` + the follow-up commit: personal partition nse_pdoc/nse_pfts (personal=1, stripped and redacted without the opt-in); kv doc/ern:cal/ern:calai/ipe:ai/brdth/dvdcal personal; INDEX_VERSION 3 dropped at boot and on any search/stats/refresh when stale by version or by content; nse_* refused to the model while stale; MIN_WRITER nse=2 (older C11-aware workers open read-only); model/MCP calls without the opt-in are history-free (no viewer cache read/write, no ERN AI extraction shown); ALRT caches SEC submissions in its own file; manifest.redact for spaced user names and quoted paths. Accepted by the privacy reviewer after 4 rounds | G2 | done |
| Without the opt-in, model/MCP calls to /api/doc and ERN download each document on every call (constant timing, no history): watch CVM load if the model asks ERN for many tickers | G2 privacy | open, low |
| RATG/TRNS still read the `ipe:ai` kv during model calls (REDACT nulls `ai`): skip the read when history-free, for symmetry | G2 privacy | open, low |
| manifest.redact cosmetic gaps: a reordered "Smith, John" survives; an unquoted path with a space outside the profile keeps its tail | G2 privacy | open, low |
| PERF excludes non-BRL positions while PORT/RISK convert them at PTAX (declared, but the three panels disagree) | G2 smoke | open |
| /api/prices/<US ticker without .US> resolves through brapi with currency BRL and unresolved:true | G2 smoke | open, low |
| ASK answer fingerprint: decide whether ask_sql.v1 / tool results get a manifest or document it out of scope until C14 | G2 review | decided 2026-11-11 (user, at the G2 acceptance): out of scope of C12 — the transcript, ai_usage and ai_reservation are the audit trail |
| Read-only worker (C11) against a contracted route that fetches and caches (prices): test the 409 / cached answer | G2 review | open |
| C09: hosts in modules outside sources/ (weather/open-meteo, vintages/ALFRED, newsfeed RSS, commodities/EIA, econcal, ecst, krns) not in the inventory | G2 review | open |
| DCFMC, FFLD, XSCR, REG derive from contracted flows but have no contract or manifest | G2 review | open |
| Panels whose snapshots are complete:false (CHART comparison, chart grid, MTF, DES, PERF stats, PORT's PERF cell): manifest or explicit waiver | G2 review | open, low |
| C10 open half: fetch official values (a published B3 factor, SGS CDI points, PTAX fixings, ANBIMA yearly DU totals, São Paulo B3 closures before 2022) and record source + date in the corpus; do not claim "validated against official data" before | C10 | done (stage3-hard, 2026-11-10; provenance caveats and what is still unfetched in the stage 3 section) |
| LEDGER UI: say whether JCP is typed gross or net (ledger stores what is typed; TRA/DVDCAL are gross) | C10 | open, decision |
| Bonificação cost basis: ledger treats it as SPLIT (total cost unchanged); Brazilian tax gives bonus shares the capitalised value — needs a tax module | C10 | open, low |
| MWR reason with several XIRR roots (says out of range); one-sided flows get no reason | C08b review | open, low |
| ASK: `SELECT name FROM sqlite_master` lists personal table names (names only, no rows) | C08b review | open, low |
| Boot JS budget headroom is small (~490/500 KB) because of new screens: load new functions lazily (C05 pattern) | C08b review | open |
| FactSet: user decisions 2026-11-10 — DCF 'Consenso' seed may be saved/exported (declared exception); /api/factset/* stays open to local clients (declared gap); snapshots.save has no server-side licence filter (declared gap) | C09 review | decided, documented in the inventory |
| **fscores.py** `price_of` must return `b.get("close_raw") or b["close"]`; **football.py** `_prices` must skip `restate_bars` when `d.get("cotahist_units") == "current"` (B3 COTAHIST bars now come restated, C08) — owners: sessions W1-2 / W1-5 | C08 review | done (roadmap-w1, 2026-11-10) — `fscores._pit_close`: COTAHIST bars give `close_raw` (as traded) to `pitshares.market_cap`, brapi bars unchanged; test `test_cotahist_bar_uses_the_traded_price`. FFLD already skipped re-restating when `cotahist_units == "current"` (in 15fc9f6, covered by `test_restate_h_prices_current_units_not_divided_again`) |
| New route modules and tables must be classified in `ai_exposure` (ROUTES/TABLES/KV), catalogued in `schema.CATALOGUE` (or `OWN_DATABASE` for own SQLite files) and registered in `app.ROUTE_MODULES` — the surprise catalogue rows are in the working tree, uncommitted | C02/C11 | done — rule now in CLAUDE.md §2 (ai_exposure, schema.CATALOGUE, manifest.FLOWS, sources_inventory) |
| Test workers still read the user's API keys from Windows Credential Manager (secrets.py step 2) even with PERSONALBB_PROFILE=test; C01 asked for separate test credentials | C08 review | done (session "test-keys", 2026-11-10) — `secrets.isolated()` (PROFILE dev/test, covers pbb_sandbox and the unit tests): no account vault, no `PersonalBB/` target, no plain/`setx` env; reads only Credential Manager `PersonalBB-Dev/<NAME>` or env `PERSONALBB_TEST_<NAME>`; `secrets.put` writes to the dev target; live checks (FRED, AISStream, Anthropic, BEA, EIA, module connectors) say "sem chave de teste"; installed app unchanged; tests `test_secrets_isolation.py`; CLAUDE.md §1 rule 6, dev.ps1 and pbb_sandbox.py docs |
| BR historical rf: a dated NTN-B/DI history source (stored DI1 covers ~1 year, older BR asof DCFs come out incomplete) | C07 | open |
| DCF share-unit cross-check by EPS (DRE lucro por ação vs net income), also for zero/negative-equity names | C07 review | done (stage3-hard, 2026-11-10; fixtures only) |
| DCF as of a date: hybrid Kd preference; hybrid cases not reproducible (FCFF vs RIM by today's sector: done 2026-11-11, stage3-hard) | C07 review | open, low |
| C11: a 0-byte main file next to a stale (> 60 s) hot -journal stays DatabaseNotReady forever (crash in the first transaction); _run_step re-checking capability rows; read-only media retrying forever; UI banner from health.schema | C11 review | open |
| thirteenf.py: add `OWN_DATABASE = "sec13f/thirteenf.sqlite"` (then drop it from schema.OWN_DATABASES) | C11 | open, low |
| Contracts: in-process callers (ASK tools, Excel BDH) not validated; `_send` still allows NaN on uncontracted routes; text stale markers → structured flags per source | C08 | done (`90867da`, C08b) — ASK/MCP results validated, NaN-safe JSON everywhere; open: Excel BDH and other direct handler callers |


## NEWS translation after a language switch — 2026-11-10 (backlog-check session; user screenshot "Translation isn't working")

| Item | Owner | Status |
|---|---|---|
| Worker was fine (149 PT headlines translated into EN in news_ai within ~1 min of `:lang en`); the panel misled: the chip kept the other language's count ("330 checked" = PT verdicts), nothing said a re-check was running, and headlines went in feed order, not display order | backlog-check | done — `newsai.ratedNow()` (count in the current language), `aiState.pending` + `onStart` → chip "checking N…" (amber), NEWS sends rows in display order (`arrange`). tsc, UI tests, build pass. Not checked in a running UI (dev servers not started); TOP/ribbon unchanged. |
| Score reused after `:lang`: a headline rated in the other language keeps score/language; only the title (if foreign) and the note are translated (`_reuse_verdicts`, feature `news_translate`); lines refused or left out get one full rating | backlog-check | done — live sandbox: 70 headlines pt→en, all reused, 40/40 PT translated, cost −35% (US$ 0.0037 → 0.0024); tests |
| ~31 EN headlines kept untranslated in PT: the model sometimes skips `tr` for a whole batch | backlog-check | done — `_rank_batch` sends foreign headlines without `tr` to one translation-only call; if that call fails they stay pending (not stored untranslated); tests |
| Review fixes (adversarial review workflow, 2026-11-10): NEWS rated with min=0 so 'relevant only' cannot hide unrated rows from the AI; MNA documents that fail cool down 10 min and are stored as unreadable after 3 tries (no new job on every poll, no head-of-line block); a 4xx stops the SEC scan at once; notes collapsed to one line in the translation prompt | backlog-check | done — tests |

## Native kernels (Rust, PyO3) — claimed 2026-11-10 (session "native-kernels")

Profiling round (2026-11-10, synthetic data through `pbb_sandbox.py`): RBT with HMM + GARCH vol target takes ~16 s, 62% in
`garch.nll` and 31% in the HMM EM (`regimes.fit`); both are sequential recursions numpy cannot vectorise. The user
approved Rust kernels for GARCH + HMM and the **PyO3** crate (MIT OR Apache-2.0; no maturin, no other crate).
Next candidates from the same round (not claimed): FCST fits (`forecast._ets_filter` / `_css` under Nelder–Mead),
PAIRSCAN (ADF Gram matrices + solve), the CVM informe-diário parser, PORTOPT extras.

| Id | Item | Owner | Status |
|---|---|---|---|
| N01 | `sidecar/native` (PyO3, abi3-py312): GARCH(1,1) likelihood + HMM k-means init and Baum–Welch EM, bit-identical to the Python code (which stays as fallback and reference); loader `native.py`, parity tests, build script, package/CI wiring | native-kernels | done — `garch.fit` 116 → 7 ms, `regimes.fit` k=4 903 → 29 ms (2,520 returns); RBT (MA + HMM + GARCH vt, expanding, WF, MC) 16.1 → 1.7 s; outputs identical except `elapsed_ms`; 16 tests in `test_native` (exact parity, switches, GIL released), also run under the embedded 3.13.17; `scripts/build-native.ps1`, `package.ps1` step 2b (`-NoNative`), CI Windows job builds it; DIAG shows `native_kernels`; `docs/dependencies.md`. Not run: a full `package.ps1` installer build, CI itself |
| N02 | Next, from the RBT profile after N01: `rulebt.monte_carlo` (0.34 s), `rulebt._forward` (0.25 s), GARCH Nelder–Mead loop in Rust (0.44 s incl. kernel) | native-migration | folded into N03 |
| N03 | User request 2026-11-11: migrate the computation of `perfstats`, `techind`, `calendar_br`, `bonds`, `garch`, `regimes`, `dcf`, `dcfmc`, `risk`, `backtest`, `rulebt` to Rust. Same contract as N01: bit-identical twins, Python stays the reference and the fallback (Linux CI has no build); I/O, handlers and registries stay in Python. Crate split into one file per module behind Cargo features, `pyfloat.rs` shared, `pyrand.rs` = twin of `random.Random` (MT19937, `random`/`gauss`/`randrange`); ABI 3. No new crate | native-migration (claimed 2026-11-11) | done 2026-11-11 — ~8,200 lines of Rust, 11 parity test files (`test_native_<module>.py`); routed kernels and what stays in Python per module in `sidecar/native/README.md`. Timings (2,520 points, Python → Rust): `techind.run_study` all studies 172 → 5.1 ms, `perfstats.rolling` 103 → 10.7 ms, DCF Monte Carlo 23.5 → 1.5 ms, `risk.analyse` 108 → 47 ms, `backtest.simulate` 4.9 → 1.8 ms, RBT (HMM + GARCH vt + MC + WF) 5.5 → 0.19 s; garch/regimes only 20–40% over N01 (the cost is the likelihood, already in Rust). Full suite 3,942 OK with the build and in pure Python; `cargo test` 9 OK. Stays in Python: I/O, handlers, registries, `Decimal` (bonds STN truncation), `statistics.*`, `round()`, dict assembly; kernels decline (→ Python) on ints in float series or NaN reaching a sort. Not run: `package.ps1`, CI, the embedded 3.13, a running worker/UI. Open: `stats.regress` is now ~2/3 of `risk.analyse`; techscreen `prior_extreme` calls a kernel per bar; rulebt could call the garch/regimes kernels Rust-to-Rust; clippy style warnings (22) |

## Roadmap wave 1 (user priorities 2026-11-10) — claimed 2026-11-10 (session "roadmap-w1"; implementer sub-agents create only new files, one integrator edits shared files)

Order chosen by the user: CFTC, fundamental scores, technical screen, options aggregates, football field; then ASK/workflow integration (wave 2+). Conditions from the user: scores respect sector and account availability, missing data never becomes zero; options analysis shows liquidity, quote age and the GEX assumptions (open interest alone does not reveal dealer positioning).

| Id | Item | Owner | Status |
|---|---|---|---|
| W1-1 | `CFTC` positioning screen (= OB-1.1): extremes ranking, historical percentiles / COT index, weekly change, speculators × managers × producers (Legacy, Disaggregated, TFF) | roadmap-w1 | built — cotscreen.py (GET /api/cftc/screen, /api/cftc/contract/<id>, public) + functions/cftc.ts (CFTC, alias POSN) + FLDS COT rows; test_cotscreen.py (37) passes; UI not opened in a browser (UI smoke pending) |
| W1-2 | `SCORE` explainable fundamental scores: Piotroski F, Altman Z (variant by sector; n/a for banks/insurers), Beneish M — components, history, missing fields; hooks in FIN, DESC, COMP, SCREEN | roadmap-w1 | built — fscores.py (/api/fscore/<t>[/summary], kv fscore:, refresh / B3 Z = side effect) + functions/score.ts; hooks: DESC scores line, FIN Actions → SCORE, SCREEN metrics piotroski/piotroski_max/altman_z/beneish_m/beneish_flag (cvm.build_screen_metrics, stamp screen:v2), FLDS rows; COMP columns not added (cold summary ≈ 5 s per peer); test_fscores.py (46) + test_w1_integration.py pass; UI not opened in a browser, no live CVM/SEC run here · 2026-11-10 (user decision): Piotroski NI = continuing income attributable to the parent, as in the paper (B3 3.11.01 less the parent's pro-rata share of 3.10; US IncomeLossFromContinuingOperationsAttributableToParent → NetIncomeLoss); Beneish keeps the consolidated NI; WEGE3 FY2025 4/9; cache fscore v3, screen v4 |
| W1-3 | `TSCR` technical screen over W lists / index members (= OB-3.3 subset): SMA crosses, N-day highs, RSI leaving oversold, abnormal volume; as-of date; results → W list or alert | roadmap-w1 | built — techscreen.py + techind.py (/api/tscr, /api/tscr/conditions, public; golden-vector parity with indicators.ts) + functions/tscr.ts; W list via launchpad.createWatchList; SALT kind "tech" (salt.py + tools.ts); FLDS row; test_techind (11), test_techscreen (52), test_salt tech case, tests/indicator-golden.test.ts in pnpm test pass; still open from OB-3.3: chart markers, W columns; UI not opened in a browser |
| W1-4 | `OPTA` aggregated options analytics (brapi chains): put/call ratios, OI by strike, OI change, max pain, GEX estimate with stated assumptions, liquidity and quote age | roadmap-w1 | built — optagg.py (/api/opta/<t>, public; refresh=1 = side effect) + functions/opta.ts (alias GEX), OPT toolbar → OPTA, FLDS PCR/max pain/GEX rows; test_optagg.py (30) passes; GEX sign labels (a/b) to confirm with the user; UI not opened in a browser |
| W1-5 | `FFLD` valuation football field: DCF ranges, peer multiples, 52-week / historical price ranges, estimates (reads dcf.py, does not edit it — C07 owns it) | roadmap-w1 | built — football.py (/api/ffld/<t>: public, personal with cases=1 via PUBLIC_WHEN) + functions/ffld.ts (alias FOOT), DCF toolbar → FFLD; test_football.py (46) passes; re-check if C07 changes dcf.calc keys; no live brapi Pro run; UI not opened in a browser |

## Roadmap wave 2 (parallel sessions started by roadmap-w1, 2026-11-10) — items that do not share files with wave 1

| Id | Item | Owner | Status |
|---|---|---|---|
| W2-1 | `NSIG` news signals: coverage acceleration per ticker, repeated themes, multi-source events, linked to price and volume | w2-newssig | done 2026-11-10 — `newssignals.py` (`/api/nsig` ranking: independent articles per (event, outlet), near-copies collapsed; z = (R − μ)/max(σ, √μ, 1) over the same 6/12/24 h window on 28 prior days, low-coverage windows dropped, < 14 windows = n/a; multi-source events ≥ N outlets in 24 h; title-term themes 7 d vs 21 d with lift; `/api/nsig/<TICKER>`: 3 windows, daily/hourly counts, session-aligned news × return × relvol, co-occurrence summary), `functions/nsig.ts` + css (ranking, @W list, detail chart, events/themes open in the NEWS reader; "Sinais" button in NEWS), ai_exposure (ranking with `tickers` personal via PUBLIC_WHEN, detail public), 14 tests in `test_newssignals`; verified live on 1448/18148 with a seeded test feed. Not run: FLDS rows (none added), a real 28-day feed history (only seeded) |
| W2-2 | Macro surprise monitor: capture the consensus known BEFORE each release (Focus, CAL feeds) from now on, actual vs consensus history, asset reaction around the release | w2-surprise | done 2026-11-10 — `surprise.py` (+ `functions/surprise.ts`, `SURP`, alias `ECSU`): poller every 15 min stores CAL's consensus per release/source (Focus, TradingView, FF xcheck) keeping the last snapshot strictly before the release (60 s guard; no published time = start of the local day), first actual after it; backfill `focus` (IPCA month / Copom meeting, survey already public before the release) and `tradingview` (archive, labelled); s = actual − consensus, z = s / sd(earlier s), null under 8; reaction d0/d1 closes (IBOV, PTAX, DI1 next Jan in bp, S&P, ^TNX bp, extra tickers) + 5-min +30/+60 for the last month, scatter with n and ρ; tables catalogued (schema.py) and public in ai_exposure; FLDS rows; CAL → SURP chip; 22 tests in `test_surprise`; live check on an isolated worker 18149/UI 1449 (capture, both backfills, SURP overview, BR:IPCA history + 5 reaction scatters, CAL chip; test dirs deleted). Not run: full `pnpm build` / `check` green (blocked by wave 1's in-progress cftc.ts/opta.ts type errors; `vite build` alone passed), a release actually captured live before its time and then compared (needs the poller running across a release) |
| W2-3 | Range-based realised vol (Parkinson, Garman–Klass, Rogers–Satchell, Yang–Zhang; = OB-1.5) vs close-to-close and implied, + statistical diagnostics of a series (distribution, skew, tails, normality, memory/Hurst; = OB-1.6, stdlib part) | w2-volstats | done 2026-11-10 — VCON: `?est=cc|parkinson|gk|rs|yz` (tails CC/PARK/GK/RS/YZ), `?ht=1` Hodges–Tompkins (cc only, n = overlapping windows in the sample), estimator × IV comparison table + overlaid rolling chart; O/H/L adjusted by each bar's adj_close/close (documented in volcones.py), large moves (unadjusted splits) flagged. New SDIAG (`memorystats.py`, `/api/mstats`, `functions/sdiag.ts`, own file because stats.ts is HP/BETA/CORR): moments with normal + bootstrap SEs, JB, D'Agostino K², histogram/Q–Q, empirical vs Gaussian VaR/ES, Hill with plot, ACF/Ljung–Box/McLeod–Li, Hurst R/S (Anis–Lloyd–Peters bias) + DFA vs shuffle null, Lo–MacKinlay VR (robust z*), ADF/KPSS; readings and limits pt/en. Tests: test_volcones (+10), test_memorystats (13); FLDS 5 rows, APIDOC, ai_exposure PUBLIC. Not run/done: Shapiro–Wilk/Lilliefors (need scipy, OB-3.7; user 2026-11-10: wait for the scipy `analysis` pack, no stdlib port); no golden values from scipy (D'Agostino checked by its null distribution); `pnpm smoke`/budget not run; README counts not updated; Alternative Terminal theme only spot-checked. Suite: 4 failures, 2 fixed (test_ai_exposure_marks VCON stubs OHLC now); left: test_app_core registry (wave-1 modules cotscreen/fscores/optagg/techscreen/football not yet in ROUTE_MODULES) and test_insiders_us end_to_end — not mine |
| W2-4 | Provider extensions: US Treasury (FiscalData) + Tesouro Nacional auctions panel (= OB-1.4); Cboe US option chains + VIX futures curve (= OB-1.7) | w2-providers | done 2026-11-10 — **Checked live first (2026-11-10):** FiscalData `auctions_query` has bid-to-cover, high/median/low, bidder splits, SOMA but **lags 3–4 weeks** (newest results 2026-10-15; later auctions listed with every field "null") and its `upcoming_auctions` is stale too → `sources/treasury_auctions.py` merges TreasuryDirect TA_WS (`securities/auctioned`, `/upcoming`, same Fiscal Service, keyless, current) over FiscalData's history; **no when-issued yield in either feed → no tail** (shown as n/a with the reason; high − median and % at high instead). Bid-to-cover recomputed = (tendered − SOMA) ÷ (accepted − SOMA) and checked: 859/859 match ±0.005 on a 2-year live pull, bidder shares 879/879 add up to the competitive award. Maturity wall from MSPD table 3 (per-CUSIP sums equal each class's unmatured subtotal, checked). Tesouro: Tesouro Transparente CKAN and apiapex.tesouro.gov.br were HTTP 503 all session, so BR auctions come from **BCB Olinda `leiloes_selic`** (`sources/selic_leiloes.py`; function needs all 8 parameter aliases, verified): offered/accepted (+2nd round), average/cut-off rate and PU, financeiro; Selic has **no bid quantity → no BR bid-to-cover** (accepted ÷ offered, labelled); zero-award rows give None rates, never 0; BR "maturity wall" = volume sold in the window by maturity year (labelled as issuance, not stock). Cboe: `cdn.cboe.com/api/global/delayed_quotes/options/<SYM>.json` (307 → cdn-api; `_SPX` for indices; IV decimal; timestamp UTC = Last-Modified; roots incl. non-standard B1SPY/SPXO); VX per-contract CSVs on cdn.cboe.com work, the www.cboe.com product list/settlement CSV were 521 → expiries computed (CFE rule, Good-Friday case tested); the CSVs **lag a few days** (newest 2026-11-06 on 2026-11-10), shown as "as of". **Built:** `auctions.py` (`/api/auct/us`, `/api/auct/us/maturities`, `/api/auct/br`), `optionsus.py` (`/api/optus/<SYM>`, `/api/vxc`), `sources/cboe.py`, UI `functions/auctions.ts` (`AUCT` US / MAT / BR tabs), `functions/optionsus.ts` (`OPTUS`, `VXC`), helper `functions/catchart.ts/.css` (category SVG charts, tokens only); ROUTE_MODULES + ai_exposure (all public) + 6 FLDS rows; no connectors.py entry (fiscaldata/cboe/bcb already listed). Tests: `test_auctions` (17) + `test_optionsus` (14) on fixtures trimmed from the live responses (`sidecar/tests/data_w2/`). **Hook for OPT/OPTA (not wired — wave 1 owns options.py/optagg.py):** `sources.cboe.expirations(sym)` and `cboe.chain(sym, expiration, root=None)` return the same dicts as `brapi_options.expirations/chain` (every `brapi_options.parse_series` key present, asserted in a test) plus Cboe extras (`root`, sizes, `iv_cboe`/`delta_cboe`/…/`theo_cboe`, `last_trade_time`); differences a consumer must handle: US T is calendar/365 (not DU/252), r is a US rate (not CDI), style american for equities/ETFs, quotes delayed ≥ 15 min, OI is Cboe's (no oi_change). Verified on an isolated worker 18143 + UI 1443 (PROFILE=test, state test-w2-providers): AUCT US/MAT/BR, OPTUS SPY/SPX, VXC rendered (headless-Chrome screenshots), all 6 routes 200. Not done/run: a Tesouro Transparente source (down), BR outstanding-stock maturity wall, tail (no WI data), Alternative Terminal theme not screenshotted, `pnpm smoke`. Python suite 2830 tests: 3 failures not mine (test_app_core registry lists wave-1 modules; 2 × test_ai_exposure_marks VCON, volcones in W2-3's hands at the time) |

## Roadmap wave 3 (parallel sessions started by roadmap-w1, 2026-11-10, after wave 1 landed)

| Id | Item | Owner | Status |
|---|---|---|---|
| W3-1 | CHART indicator library + study registry (= OB-3.1/OB-3.2): Keltner, Donchian, Supertrend, PSAR, CCI, Williams %R, MFI, CMF, Aroon, Vortex, TRIX, KST, StochRSI, ROC, KAMA, PPO, pivots…; one registry entry each, shared golden vectors with `techind.py` | w3-studies | built — studyregistry.ts (34 studies, 21 new in indicators.ts) = techind.STUDIES, GET /api/studies (public), FLDS TECH_STUDIES, CHART usage/help; tests studies.test.ts + indicator-golden (54 new cases) + test_techind; not run live in the app; open: editable params, intraday pivotRef/firstSessionComplete, rawHigh/rawLow nulls, `CHART CCI US` parsing |
| W3-2 | Options strategy builder with templates (iron condor, butterfly, strangle, calendar, spreads; automatic leg selection, P&L curves at several dates, probability of profit under stated assumptions) + earnings implied move (near straddle vs historical post-earnings moves) | w3-optstrat | built — optstrat.py (OSTR) + earnmove.py (ERNM), ostrat.ts/ernmove.ts, GET /api/ostr, /api/ernm (public, refresh=1 = side effect), FLDS OPT_STRAT_POP/OPT_EARN_IMPLIED_MOVE, links OPT/OPTUS → OSTR, ERN/OPTUS → ERNM; tests test_optstrat + test_earnmove; no live brapi/Cboe run |

User decision 2026-11-10 (roadmap-w1): the packs Phase 0 (OB-0.1–0.7) and then `REG` with statsmodels (OB-3.4/3.5, scipy extras OB-3.7) come **after waves 1–4** of this roadmap; roadmap-w1 will claim them then.

## Roadmap wave 4 — ASK and workflows (roadmap-w1, 2026-11-10; MCP bridge OB-4.1–4.3 already done by backlog-check)

| Id | Item | Owner | Status |
|---|---|---|---|
| W4-1 | ASK structured output (= OB-5.3 + tables): `show_chart` / `show_table` tools, validated server-side, drawn with the terminal's own helpers, "abrir como painel" when the data came from a known route; + follow-up chips (OB-5.1) | roadmap-w1 | built — ai.py show_chart / show_table / suggest_followups tools validated server-side, aichart.ts answer cards (terminal chart/table helpers, CSV export, "abrir como painel" via the route's function or the internal ASKV panel), follow-up chips; aichart now loads lazily with the first ASK render (boot budget). Tests: test_ai_charts (9), tsc/build/budget green. Not run: a live ASK session (real model never called) or a UI drive |
| W4-2 | ASK screen awareness (= OB-5.5): open panels (command, tickers, params) as context, `read_panel` through `api_get` with the exposure policy and `allow_portfolio` | roadmap-w1 | built — the UI sends the open panels' commands (never their data; personal ones hidden without the opt-in, RTN only by name), ai.screen_panels sanitises them into <paineis_abertos>, read_panel runs only routes panel_routes derives, through api_get with the exposure policy and allow_portfolio; RTN is a system panel and never openable by ASK (worker _NOT_AUTOMATION + ai.ts hostOpen). Tests: test_ai_panels (11, incl. RTN). Not run: live ASK or UI drive |
| W4-3 | Custom reusable workflows (= OB-5.4): save a thread or a hand-built sequence as a parameterised workflow ($TICKER, $PERIOD…), catalogue next to the predefined ones | roadmap-w1 | built — aiworkflows.py: user workflows in table ai_workflow (NEVER for ASK, catalogued in schema.py), GET/POST /api/ai/workflows (+delete/import/sync/render/distill, served through ai.ROUTES_*), parameters ($TICKER, $PERIOD…), pins, account sync key pbb.askwf (sync.ts), distill via structured output (forced tool_choice returns 400 on Opus 5.5 / Sonnet 5.5 / Fable 5.1). Tests: test_aiworkflows (11), mocked model only. Not run: a real distill call, sync between two computers, UI drive |
| W4-4 | Command routines (= OB-4.4): `.pbb`-style scripts of queries, calculations and exports with variables, B3-calendar dates, foreach; run history | roadmap-w1 | built — routines.py (RTN, ROUTE_MODULES; tables routine/routine_run + index catalogued; routes and tables NEVER for ASK), routinerun.ts + functions/routines.ts (editor, variables, B3-calendar dates, FOREACH over W lists, exports, history; runRoutine() hook for workflows), CSV meta lines cleaned in ui.downloadCsv. Tests: test_routines (27), tests/routines.test.ts (13, in pnpm test). Not run: a UI drive of a real run against a test worker |

## Roadmap wave 5 — planned (roadmap-w1, 2026-11-10; remaining items of the user's roadmap, in this order after waves 3–4 are verified and pushed)

| Id | Item | Owner | Status |
|---|---|---|---|
| W5-0 | Close waves 3–4: UI check of every new screen (waves 1–4) on an isolated instance (agent ports), commit + push from a private index | w5-agent1 (2026-11-10) | done (`58dd3be`) — every wave 1–4 screen checked on an isolated instance (UI 1441 / worker 18141, PROFILE=test, PersonalBB-Dev dirs) in both themes: CFTC, SCORE, TSCR, OPTA, FFLD, NSIG, SURP, AUCT US/MAT/BR, OPTUS, VXC, VCON (YZ, HT), SDIAG, 9 new CHART studies, OSTR, ERNM, ASK (screens without a key: home, workflows popover/editor, history, settings), RTN (editor, validation error, save, 2-step run, history); no console errors, no raw undefined/NaN, missing data shown as —/n/d. Fixed: VXC as-of age "1 dias" → singular. Not verifiable here: SURP with captured consensus (empty state only), ERNM for a US ticker (no test SEC user agent), ASK answers with chart/table cards and follow-up chips (no Anthropic test key), FFLD with saved DCF cases. Cosmetic, open: RTN history numeric headers left-aligned |
| W5-1 | DCF Monte Carlo: distribution of per-share values varying growth, margins, investment and discount rate, with sensitivity (tornado) of the main drivers; reads the DCF engine, new module (check first whether C08b is editing `dcf.py`) | w5-agent1 (2026-11-10) | done (`958d9d0`) — `dcfmc.py` (GET /api/dcfmc/<T>, PUBLIC; refresh=1 = side effect) reads `dcf.calc` once (same query, incl. the DCF screen's `a=` via the DCFMC button) and re-values each draw with the engine's own project / fcff_value / bridge (parity with the engine to 1e-9, else no distribution). Drivers, independent: revenue growth and EBIT margin (additive level shift of the whole path), capex % of revenue (lognormal, median 1), WACC, terminal g; σ from the company's FY history (≥ 4 points; clamped to a cap and flagged) or stated defaults (3 / 2 pp, 0.25 log, 1 / 0.5 pp), user-overridable. Draws with WACC ≤ g + 0.5 pp, revenue ≤ 0 or non-finite values are rejected and counted (> 5 % → truncation banner; < 50 % valid → unreliable). Output: P5–P95, mean/sd, 40-bin histogram (P1–P99 edges), P(value > price), tornado P10/P90 per driver. No DCF value or incomplete as-of coverage → no distribution with the DCF's reasons; RIM (banks) refused explicitly. UI `DCFMC` (alias MCDCF; button in DCF), FLDS DCF_MC_DIST/DCF_MC_PROB, docs/dcf-monte-carlo.md. Tests: test_dcfmc (34; parity incl. stub/mid/exit/scenarios, independent re-evaluation of draws, rejection counts, tornado ends). Adversarial review (Sonnet): 4 major + 7 minor fixed (DCF assumptions carried, incomplete base refused, history σ capped, rejection banner, PT/EN strings, overflow inputs). Not done: RIM support, NWC/D&A/tax perturbation, growth↔margin correlation, outlier-year exclusion; no live run with real prices/WACC (no test brapi key: checked with typed WACC/price) |
| W5-2 | SEC XBRL frames screening (the only provider item of the roadmap not done: 13F and Form 4 = OB-2.2/2.3 done): cross-sectional screen of us-gaap concepts per period via `/api/xbrl/frames`, SEC rate limiter of OB-2.1 | w5-agent1 (2026-11-10) | done (`4b2379f`) — `sources/edgar_frames.py` (SEC frames API through net.get_json → `_throttle("SEC EDGAR")` 0.11 s, 3 workers; disk cache DATA_DIR/sec_frames with case-safe names, 30 d TTL for closed periods / 1 d recent, 400 MiB cap, stale copy on 403/network/bad body, 404 cached as "no frame") + `xbrlscreen.py` (GET /api/xscr: PERSONAL, public without tickers=; refresh=1 = side effect; /api/xscr/concepts PUBLIC). Metrics: revenue, gross/operating/net income, assets, liabilities, equity, cash, long-term debt (noncurrent only), OCF, capex, EPS; derived margins, ROE, ROA, D/E, current ratio, FCF, revenue/EPS YoY growth. Synonym concepts by priority with the concept shown; balances at the period-end instant; derived value null when an input is missing, a denominator ≤ 0, or inputs end > 45 days apart; growth only with the same concept in both years ~1 year apart; missing / invalid / misaligned counted separately, never zero. UI `XSCR` (alias FRAMES): conditions with pt/en number entry (0,2 · 20% · 1,5B; ambiguous refused), period menu (ended periods only, partial-universe flag), W list export, CSV (formula-safe), method tab; FLDS XBRL_FRAMES_SCREEN; docs/xbrl-frames-screen.md. Tests: test_xbrlscreen (51, fixtures, throttle with a frozen clock), apps/desktop/tests/xscrvalue.test.ts. Adversarial review (Sonnet): 4 major + 10 minor fixed (NTFS cache collision, misaligned fiscal ends, concept switch in growth, decimal comma). Not run: any live SEC request (no test SEC user agent), so frame sizes/latency and the real universe are unmeasured; `shares_outstanding` (dei) dropped until checked live |
| W5-3 | New functions in ASK/MCP: CFTC, SCORE, TSCR, OPTA, FFLD, NSIG, SURP, AUCT, OSTR/ERNM, studies → MCP route catalogue categories + pinned tools, ASK tool descriptions, and ready workflows (e.g. "analisar empresa": DESC + SCORE + FFLD + NSIG + OPTA with $TICKER) | w5-agent1 (2026-11-10) | done — MCP (`mcp.py`): categories for the wave 1–5 modules (none left in "other") and 14 new pinned tools: fundamental_scores, dcf_monte_carlo, cftc_positioning, technical_screen, options_analytics, option_strategy, earnings_implied_move, us_options_chain, vix_futures_curve, news_signals, macro_surprise, treasury_auctions, series_diagnostics, chart_studies (FFLD, the NSIG ranking and XSCR stay unpinned: personal with cases/tickers, public form via get_data). `apidoc.ROUTE_DOCS` notes for CFTC, SCORE, FFLD, NSIG and SURP routes (they had no docstring: summaries feed the ASK route catalogue and MCP descriptions). ASK (`ai.py`): how-to tips for SCORE, FFLD, DCFMC, XSCR, CFTC, TSCR, OPTA/OPTUS/VXC/OSTR/ERNM, NSIG, SURP, AUCT, SDIAG/VCON/studies; read_panel routes for SCORE, OPTA, ERNM, NSIG with a security, AUCT US/MAT/BR, CFTC, SURP, VXC. Ready-made workflows (`askflows.py`, pt/en, product text: never stored or synced): Analisar empresa ($TICKER: perfil, SCORE, FFLD + DCFMC, NSIG, OPTA, síntese), Resultado e opções (ERNM, OPTA, OSTR), Macro (SURP, CFTC, AUCT), Triagem técnica ($UNIVERSE), Triagem EUA por XBRL ($PERIOD); listed in ASK → Workflows next to the user's, rendered by id in the UI language, "Editar" opens a copy; What's New entry. Tests: test_askflows (9: both languages validate, every route a step names exists and is open to ASK without the opt-in, read_panel routes, MCP pins/categories/summaries) + the existing MCP/ASK/workflow suites. Not run: a live ASK run of the workflows (no Anthropic test key), an MCP client session |
| W5-4 | Packs Phase 0 (OB-0.1–0.7), then `REG` with statsmodels (OB-3.4/3.5) and the scipy extras (OB-3.7: Shapiro–Wilk, Lilliefors, distribution fits) — user decision: after waves 1–4 | w5-packs (2026-11-10; started by the user, in parallel with Agente 1 on W5-1–W5-3) | done — OB-0.1 (0cef660), OB-0.2–0.7 (a0f25c9); OB-3.4 `REG` (regression.py, reg.ts: OLS/GLSAR, nonrobust/HC0/HC1/HC3/HAC, DW/BG/BP/White/JB/VIF, rolling betas; levels joined before transforming; NIST Longley certified values), OB-3.5 `PAIR` extras (Johansen with MHM 1999 critical values — own k_ar_diff=0 path because statsmodels 0.15 pairs Δy_t with y_t there; Granger both ways on log returns; MacKinnon 2010 finite-sample critical values incl. the T⁻³ term, which also fixed the stdlib N=2 1 % β₂; stdlib ADF/EG kept without the pack), OB-3.7 `SDIAG` extras (Shapiro–Wilk, Lilliefors, Anderson–Darling, MLE fits normal/t/skew-normal/Laplace with implied VaR/ES). Two independent statistical reviews; findings fixed. README counts updated (162 functions, 3500+ tests, packs). Browser check 2026-11-10 on an isolated instance (1456/18156, embedded 3.13 worker, throwaway packs dir): REG install card → Install from the wheelhouse → REG/PAIR/SDIAG extras render, SOURCES → Packs install/remove, both themes; fixed after it: removal now reports `cleanup_pending` when loaded DLLs keep the renamed folder until the next start, packs.json licences in SPDX and disk estimates incl. compiled bytecode. Open: the CI packs job needs a run without [skip ci] |

## Next steps after wave 5 (planned 2026-11-10 by roadmap-w1; unclaimed — the user chooses whether and when)

Order inside the user's roadmap: W5-0 → W5-1 → W5-2 → W5-3 → W5-4. With W5-4 (packs Phase 0, then `REG`, `PAIR` Johansen/Granger/MacKinnon, scipy extras) the roadmap of 2026-11-10 is complete. Beyond it, already planned in `docs/openbb-implementation-plan.md` and still open:

| Id | Item | Needs |
|---|---|---|
| OB-1.2 | Fama–French factors in FACT/FCTR (US, Developed, Emerging, 5F, MOM) | stdlib |
| OB-1.3 | NY Fed markets: SOFR percentiles, RRP, SOMA, primary dealers | stdlib |
| OB-1.8 | EIA dashboard, USDA PSD (Brazil crops), Fed nowcast pack, FINRA ATS | stdlib (EIA key) |
| OB-2.4 | N-PORT / N-MFP look-through ("which funds/ETFs hold X") | stdlib, after OB-2.3 |
| OB-3.6 | Factor risk decomposition, rolling betas with t-stats | stdlib (or `analysis` pack) |
| OB-4.0 | UI↔worker token | **user decision** (a required token breaks Excel WEBSERVICE formulas and the notebook client) |
| OB-4.5 | Link channels carrying date range / country / series id, not only the ticker | — |
| OB-4.6 | Nightly connector contract tests against the real sources | — |
| OB-4.7 | Worker-side chart images (matplotlib) for reports, TEAR, SNAP | `plots` pack (optional) |
| OB-5.2 | ASK feedback per answer (local only) + regression export | — |
| OB-5.6 | External MCP tools inside ASK (allow-list, consent per server) | — |
| OB-5.7 | Quote highlight inside PDFs in DOCS | pdf.js or an optional pack — **ask before adding** |
| — | Consolidation stage 2 (C08b, C09, C10, C12 → gate G2) | owned by the consolidation session |

## User decisions register (collected 2026-11-10 by roadmap-w1; the dated entries elsewhere in this file stay authoritative)

Dependencies:
- 2026-11-09 — third-party Python libraries allowed as user-installed **packs** shipped with the product (CLAUDE.md §3, `docs/openbb-implementation-plan.md` §1/§10): D1 wheels **bundled** in the installer; D2 **scipy and statsmodels included** (`analysis` pack with numpy, pandas, patsy); D3 indicators **also computed in the worker** (golden-vector parity with the TS ones); D4 **matplotlib** only server-side, optional `plots` pack; D5 **MCP bridge: yes**. `pydantic` = optional `schema` pack.
- 2026-11-10 — stdlib is the default, not a rigid rule, but **always ask the user before adding any new dependency** (Python, npm, Rust, dev/test tools); an approval covers only the library it named.
- 2026-11-10 — **PyO3** approved for the Rust GARCH/HMM kernels (N01), no other crate, no maturin.
- 2026-11-10 — for W5-4 the user approved "the libraries you need to accomplish your tasks" (in conversation with w5-packs); used: the `schema`/`analysis`/`plots` packs' locked closure only (incl. statsmodels 0.15's formulaic, narwhals, interface-meta, wrapt; pip 26.3 as the installer tool) — `docs/dependencies.md`.
- 2026-11-10 — **packs Phase 0 (OB-0.1–0.7), then `REG`/statsmodels and the scipy extras come after waves 1–4** of the roadmap (W5-4). No package can ship before `packs.py` exists.
- 2026-11-10 — Shapiro–Wilk / Lilliefors / distribution fits **wait for the scipy pack; no stdlib port** (W2-3).

Methodology and product:
- 2026-11-10 — roadmap conditions: scores respect sector and account availability; **missing data never becomes zero** (partial results flagged with the missing fields); options analytics always show liquidity, quote age and the GEX assumptions — open interest alone does not reveal dealer positioning.
- 2026-11-10 — Piotroski NI = **continuing income attributable to the parent**, as in the paper (B3 3.11.01 less the parent's pro-rata share of 3.10; US IncomeLossFromContinuingOperationsAttributableToParent → NetIncomeLoss); Beneish keeps the consolidated NI.
- 2026-11-10 — Piotroski F7 (equity issuance): share inflows up to 0.5% of start-of-year book equity are immaterial (B3); US weighted shares may rise up to 0.5%; stated in the SCORE method tab.
- 2026-11-10 — OPTA GEX dealer sign is a **user-selectable hypothesis**: (a) dealers long calls / short puts (call GEX +, put GEX −, the common convention, default), (b) the inverse, (c) unknown → gross unsigned gamma only.
- 2026-11-10 (G1) — DCF fully historical by default (hybrid only as a marked opt-in); ASK default-deny exposure with the portfolio opt-in; OBT mode=market refused to ASK; dev download cache separate from the installed app; BTST eligibility rules kept for now.
- 2026-11-10 — dev/test profiles (and `pbb_sandbox.py`, unit tests) **never read the user's real API keys**; only `PersonalBB-Dev/<NAME>` or `PERSONALBB_TEST_<NAME>` (CLAUDE.md §1.6).

Process:
- Commits only when the user asks; message prefix `[skip ci]` unless the user asks for CI; commits are built in a private `GIT_INDEX_FILE` with only the session's own hunks (the default index is shared). 2026-11-10: the user asked roadmap-w1 to commit and push finished waves to `main` (local and GitHub).
- Every new GET route/table/kv namespace is classified in `ai_exposure.py` (unclassified = refused).

Decisions still pending (the user's call): OB-4.0 UI↔worker token; B3 order execution from the panels (research in `docs/pesquisa-execucao-ordens/`); `brapi_opt_capture` public vs personal; BTST cash-like ETFs dropped as flat assets; BTST eligibility unification (kept for now).


## Follow-ups from the wave 3–4 reviews (roadmap-w1, 2026-11-10; open, unclaimed)

| Item | Source | Status |
|---|---|---|
| CHART intraday pivots: `charts.ts` does not pass `firstSessionComplete` / `pivotRef`, so 1D shows no PIVOT/FIBPIV levels and 5D starts on day 3 | W3-1 review | open |
| CHART missing data: `toBar`/`Bar` have no `rawHigh`/`rawLow`; `resample()` still fills missing volume and high/low instead of null, so high-low studies can see a fake zero range bar by bar | W3-1 review | open |
| Worker study registry (`techind.STUDIES`, OB-3.2) is metadata for `/api/studies`; running a study for a ticker in the worker (W columns, TSCR, SALT, ASK) is OB-3.3 wiring — check param keys/outputs against the functions, PIVOT vs FIBPIV (`fib=True`), port `pivotKeys` and `runStudy` | W3-1 review | open |
| Study colours: the 21 new studies use the existing hard-coded palette in `studies.ts` (hex, `#555` level lines), not `--bb-*` tokens; dark theme not checked visually | W3-1 verify | open |
| Formulas checked against hand computations and second implementations, not published tables (StockCharts/TA-Lib); add published-table cases to the golden fixture when available. KAMA flat window ER = 0 (TA-Lib uses 1) is documented in the registry | W3-1 review | open, low |
| `command.ts`: `CHART CCI US` reads CCI as a study, not a ticker (same as MA/ATR today); `/api/studies` has no `apidoc` ROUTE_DOCS entry; CHART usage line not generated from STUDY_TAILS | W3-1 integration | open, low |
| OSTR/ERNM: worker `errors` strings are Portuguese only and parameter errors leak raw Python text; some CSS uses `--text-muted`, `--stale`, `--c-btn`, `--up`, `--down` instead of `--bb-*` tokens | W3-2 review (rejected by the fixer as out of scope) | open |
| ERNM: an expiry on the reaction day itself is never used (weekly options, Friday reactions); a release yesterday after the close may be measured against today's unfinished bar (not reproduced); an explicit past `date=` still says "next date overdue, give date=" | W3-2 verify | open |
| OPTUS shows OSTR/ERNM buttons for indices and ETFs too (OSTR resolves SPX/VIX roots; ERNM has no results for them) | W3-2 verify | open, low |
| README: OSTR and ERNM missing from the function list | W3 integration | open, low |
| ASK `read_panel`: routes derived only for CHART, GARCH, VOLS, FIN, DIV, COMP, EST, DESC, GD, CN, FOCUS, NEWS, SERIES, CURVE, MACRO (+ personal ones with the opt-in); other functions fall back to api_get; CHART short periods read years=1 | W4-2 | open |
| ASK: `PERSONAL_FNS` kept twice (ai.py authoritative, aichart.ts mirror); long ASK help text in `register()` not updated for charts/panels/workflows; routine run in a chosen existing panel slot (`pbb:rtn-open`) not built | W4 reports | open, low |
| OB table rows OB-5.1, OB-5.3, OB-5.4, OB-5.5 and OB-4.4 still say "planned": they were delivered as W4-1..W4-4 — update the OB rows | W4 integration | open |
| `.claude/launch.json` has no `*-test-*` entries for the agent ports 1440-1459/18140-18159, so previews of test instances cannot use preview_start | W4 integration | open |
| Full `smoke.mjs` run of every function: Playwright installed 2026-11-10 (user-approved dev tool); only a subset ran (CHART, OSTR, ERNM, ERN, OPT, OPTA, OPTUS, EVTS: 8/8 ok on 1457/18157). The user asked not to re-run it now | wave 3 final fix | open — run when the user asks |
| UI check of every wave 1–4 screen in both themes on an isolated instance | = W5-0 | done (`58dd3be`) |
| Live ASK run of the ready-made workflow "Analisar empresa" (WEGE3, isolated instance 1444/18144, PROFILE=test, the user's key stored by the user as a PersonalBB-Dev test key; ≈ US$ 1.8 incl. retries): charts, tables, follow-up chips, open_panel, missing data said as such, OPTA liquidity / quote age / GEX hypothesis stated. Bugs found and fixed: (1) an answer cut while its tools ran (page reload, worker stop) left tool_use without tool_result in the stored conversation → every next question HTTP 400 — `ai.repair_tool_pairs` completes them on load (also repairs stored conversations); (2) the answer written together with its charts / tables / chips got one more model call that wrote it again (≈ 2× cost) — the turn now ends there unless an output was rejected; (3) /api/fscore/<T> (≈ 20 k chars per year) came cut to the model — the workflow reads ?years=1 for the components and ?years=4 for the totals. Tests: test_ai_resume (9); fixes (1)–(3) re-checked live | W5-3 live run (w5-agent1, 2026-11-10) | done |
| ASK citation chips show "fonte n/d" for /api/security, /api/prices, /api/ffld, /api/dcfmc (no source / as-of fields that ai.provenance reads) | W5-3 live run | open |
| First-run wizard "Abrir o principal" saved panels with negative sizes (float w/h −0.25) when the window was narrow (≈ 800 px): the desk drew off-screen until pbb.panels was cleared | W5-3 live run | open |
| A workflow run is lost when the page reloads (Vite reload from another session's save, or F5): runSteps does not resume at the next step | W5-3 live run | open, low |
| CI flake (run for e433ffb, job "Worker with packs", Windows): `packs` caches the integrity check by the marker's `st_mtime_ns` (`_intact_cache`, also `_disk_cache`), so a marker rewritten in the same timer tick reads as unchanged; test_packs now moves the mtime forward explicitly. packs.py itself: key on size + mtime + ctime (or the marker bytes) | CI 2026-11-11 (w5-agent1) | open, low (owner: packs) |


## Consolidation stage 3, first part (C13, C14, C15 crypto review; strong-model review of C07/C10) — session "stage3-hard", 2026-11-10 (not committed)

Check round on the working tree (2026-11-11, after the follow-ups below): Python 3.12 and the bundled 3.13.17 (a scratch copy whose `._pth` points at sidecar/src and sidecar/tests, so child processes import the worker) — 3780 tests OK on both, no failure and no expected failure left; `tsc --noEmit` and the UI unit tests pass. Live smoke on an isolated worker (18151, PROFILE=test, 2026-11-10): /api/health, /api/admission, /api/ai/status policy, /api/vault/status `unreadable`, an as-of DCF, health at 3 ms while the DCF ran; a model call answers "sem chave de teste". Not exercised: the installed app, a real provider call, the new UI texts in a browser (vault_loss dialog, SOURCES unreadable note, DCF "choose the model" chip).

| Id | Item | Owner | Status |
|---|---|---|---|
| C15-crypto | Independent review of the vault's HMAC/scrypt scheme and its versioned format | stage3-hard + K3-vault | done — docs/vault-crypto-review.md (two separate readings). Cipher sound, kept. Fixed in the client, no stored byte changed: tag-input ambiguity for names with `\|` (F2), malformed server answers (F3/K9), one bad item no longer puts the vault in "reset" state (`unreadable` in /api/vault/status, K3), password change asks before dropping unreadable rows (`vault_loss`, K4), key stored before session (K6), migrate deletes the local key only when the vault copy opened to the same value (K7), sign-out during a refresh (K8), lone surrogate in a setting (K13). "End to end" wording corrected (README, vault.py, settingsync.py, auth-v2.md). Not verified: the `vault_loss` confirm dialog in a browser; SOURCES does not show `unreadable` yet. The rest of C15 (real PostgreSQL tests, remote schema comparison, sync conflict, machine-vs-account scope) is unclaimed |
| C10-review | Corpus independence + official values | K3-corpus | done — 79 cases, 94 tests; 8 weak cases strengthened (no pasted product output found), 31 product mutations each caught; official values fetched 2026-11-10 and stored with URL/date under sidecar/tests/corpus/fixtures (18 files): SGS CDI (2014–2017, 2019–2021, 2023–2025) and accumulated factors, PTAX (Feb 2024 and the 2024 year end, 7 currencies), ANBIMA 2001–2050, B3 sessions 2010–2021 from COTAHIST plus calendars, B3 events of MGLU/ITUB/PETR/VALE with real as-traded closes around seven events, NYSE 2020–2028, VX expiries, Excel XIRR, NIST quantiles; `official` class requires a stored fixture. Two product bugs found and fixed (C10-B2, C10-B3 below). Provenance caveats: B3 calendar pages before 2021 and the NYSE pages are Internet Archive copies; the accumulated DI factor is from calculadorarendafixa.com.br ("Powered by B3"); brapi's key-less answer is the product input for events (third party). docs/financial-corpus.md |
| C07-review | DCF point-in-time adversarial review | K3-dcf | done — look-ahead fixed: as-of beta used today's dividend-adjusted series; also brapi bars restated by events listed after their download, US share count across a split, growth across a missing fiscal year, hybrid share_scale unmarked; superseded statements / share-count filings give incomplete coverage; EPS share-unit cross-check (with P/B); FCFF vs RIM as of a date no longer reads today's sector/SIC: dated FCA sector when the zip is cached (column names checked against CVM's real 2021 file), else the form of the as-of statements, else incomplete asking for `model=`; hybrid marks today's label. Vintage proof sidecar/tests/test_dcf_vintage.py (65 tests: byte-identical as-of result on a later world incl. a reclassified company; injected leaks as tests); hand recomputation matches. Validated on fixtures only; the insurer statement-form labels are from memory (wrong labels ask for `model=`, never a wrong model) |
| C13 | Admission, queues and cancellation | K3-queues | done — admission.py + docs/admission.md: HTTP lanes with bounded queues (fast/stream/cpu/general), 503/429 + Retry-After, download cap 24 total / 6 per host, ALGO on a bounded job queue (2 run, 8 wait), cancellation tokens (client disconnect, queued job removal, process-tree kill), 0.5 ms interpreter switch interval, one UI retry for GETs on 503. Measured (scripts/loadtest_admission.py, fixtures, 18150): health p95 6 ms with every lane full; cancel terminal in 198 ms; cached GET p95 met unless the general lane itself is full (then refused at once). Not exercised: live mode, the installed app, the UI retry in a real window. Follow-up 2026-11-11: `admission.answered()` (called by app `_send`, `_send_raw`, end of `_send_stream`) — a client hanging up right after a complete answer was sometimes counted as a disconnect and its token cancelled (intermittent test_admission_http failure); admission tests 8 runs in a row OK |
| C14 | ASK cost | K3-askcost | done — aibudget.py + docs/ask-cost.md: atomic worst-case reservation per call (BEGIN IMMEDIATE, table ai_reservation), settle to real usage, conservative spend after timeout/cancel/broken stream, release when not sent or on an HTTP error, stale sweep (30 min), limits call_usd 3.50 / turn_usd 4.00 / max_output_tokens 32000, policy block in ASK → Ajustes and /api/ai/status; test_ai_budget.py (43: thread and process races, no-bypass guard), test_ask_policy.py (16: scripted model vs the real tool layer). No real provider call was made; provider billing behaviour is from documentation; dark theme checked by computed colours only |

Decisions for the user (from this round):

| Decision | Source | Recommendation |
|---|---|---|
| Vault guarantee: "protected against a database copy, not against the accounts server" (the password is sent at sign-in) | C15 F1/K1 | **decided 2026-11-11 (user): accept and document** — wording already corrected (README, vault.py, settingsync.py, auth-v2.md, docs/vault-crypto-review.md); accounts v3 not scheduled |
| Accounts still on an administrator-issued personal key use it as the vault secret: require a password | C15 K2 | yes |
| A pre-v2 installed client on a password account probably offers "reset vault" (wipes it for every device) — unverified, needs an old installer; fix is a server gate | C15 K5 | confirm, then gate; avoid that combination meanwhile |
| scrypt N=2^15 below current guidance; public username salt; password rule accepts weak 10-byte passwords | C15 F4/F5/K10 | enforce the strength meter now; cost and salt with a v2 format |
| Read-only check of the Postgres logging settings of the accounts project (could log sign-in parameters) | C15 F1 | authorise |
| DCF as of a date: FCFF vs RIM — resolved without today's label (see C07-review). To confirm: (a) literal reading "contradiction with today's label → incomplete" was not implemented because it breaks as-of invariance; (b) names that now change model as of a date (insurance brokers, exchanges: FCFF instead of today's RIM) or are asked for `model=` (holdings with mostly equity income, US asset managers / REITs with unclassified balance sheets) | C07 | accept; a dated US SIC needs filing-header downloads |
| DCF: "superseded statement → incomplete" for any year in the window (strict) or only when newer than the base used | C07 | keep strict, review after a sweep of real names |
| DCF: P/B vs EPS unit conflict leaves the count unverified (no per-share value) or EPS wins | C07 | keep conservative |
| DCF UI: the "Consenso" seed fills today's estimates also with a date set | C07 | disable in as-of mode |
| Interpreter switch interval 0.5 ms + one cpu-lane thread (two threads computing at once get about a third of the work done) vs 5 ms and 1–2 s health latency under computation | C13 | keep 0.5 ms |
| Caps: 6 ASK streams, 24/6 downloads, 8 queued backtests, 6 notebook servers; the cpu-lane route list | C13 | accept, tune from /api/admission |
| ASK reservation of the fallback attempt | C14 | **decided 2026-11-11 (user): strict ceiling, real prices** — done: `ai.FALLBACK_PRICES` (Claude Opus 5 / Opus 4.8 at US$ 5/25, Claude Sonnet 5 at 2/10; Anthropic's pricing page fetched 2026-11-11), the attempt is reserved at `aibudget.dearest_fallback()`; Opus 5.5 cold step reserves US$ 1.87 instead of 2.91 (output shrinks after about US$ 3.13 spent on a US$ 5 day, was 2.10) |
| HTTP error responses release the reservation (assumes errors are not billed) | C14 | accept |
| ai.PRICES may be stale | C14 | done 2026-11-11 — checked against the pricing page: Sonnet 5.5 cache read 0.20 → 0.10; the rest matched; PRICES_CHECKED = 2026-11-11 |
| ASK answer fingerprint: no manifest (model output cannot be recomputed); the transcript, ai_usage and ai_reservation are the audit trail | C14 / G2 | document as out of scope of C12 |

Follow-ups (open, unclaimed):

| Item | Source | Status |
|---|---|---|
| C10-B2: `futures.is_trading_day` said B3 traded on São Paulo holidays when it was closed | C10 | done (2026-11-10/11) — `futures.SP_CLOSURES`: 48 explicit days 1998–2021 backed by stored rows (B3 COTAHIST files and calendars); not a rule (B3 traded on 9 Jul and 20 Nov 2020, on 20 Nov in 2000–2003); includes 12 Jun 2014 and the Holy Thursdays of 1998 and 1999. 1998–2009 rest only on the absence of quotes (Bovespa cash equities; BM&F's own calendar before 2008 not retrieved). Before 1998 the regime differs and is not modelled |
| C10-B3/B4: provider share events that are wrong | C10 | done (2026-11-11) — `brapi.NET_ZERO_EVENTS` (ITUB3/ITUB4 2011-10-31: prices before it were 100 times too large; Vale ON/PN 1997-04-18: halved) and `brapi.MISDATED_EVENTS` (two ITUB4 bonus rows listed on their first ex session, 2007-10-01 and 2008-06-02), applied by `brapi.share_event_item` at both ingestion points; each entry confirmed on B3's as-traded quotes and pinned by a test to the stored rows. Only ITUB, PETR, VALE and MGLU were searched |
| C10-B5: Vale "GRUPAMENTO 0,1" of 1996-04-10 — prices show a factor of 0.008 (PN 146.00 per thousand → 18.25 a share), so Vale prices before it were 12.5 times too small | C10 | done (stage3-hard, 2026-11-11) — `brapi.FACTOR_CORRECTIONS` for both classes, from quote rows already stored; no expected failure left in the suite |
| **B3 data collection**: `sources/cotahist.py` says B3 states its site data may not be collected automatically (the product only parses hand-downloaded files). This round fetched COTAHIST yearly/daily files by script (about 170 MB, 2026-11-10/11) and made 2088 HEAD requests to build corpus fixtures; nothing in the product or tests fetches them, and only session dates and about 60 quote rows are stored. The user decides whether to keep those fixtures or re-derive them from hand-downloaded files; no further scripted B3 fetches | C10 | open, needs a decision |
| Corpus official values still not fetched: B3 sessions before 1998 and BM&F's calendar before 2008; share events of issuers beyond ITUB/PETR/VALE/MGLU; CDI outside the three stored windows; BCB Calculadora do cidadão (needs a form submission, which needs the user's approval); Haug/Hull table values stay `published_reference` | C10 | open |
| Vault UI added but not opened in a browser (needs a signed-in account): SOURCES names `unreadable` items and suggests signing in again before a reset; the `vault_loss` confirm in the password dialog | C15 | open (visual check only) |
| Vault v2 format + server gate (docs/vault-crypto-review.md §4, §6): only after the decisions above and the PostgreSQL tests of C15 | C15 | open |
| `app.h_prices` serves brapi bars of mixed restatement vintage on the free plan (DCF handles it; BETA and CHART do not); BR share counts before 2020 need the FRE path of pitshares; `dcf._price` ignores refresh=1; EPS unit rule on real CVM filings (10–30 MB per year download) | C07 | open |
| C13: per-request thread pools do not carry the cancel token (`admission.carry` unused); a cpu-lane computation is not interrupted when its client leaves; 13F / M&A / pack install have no cancel; `nse` refresh can start a few threads in a burst; POSIX kill_tree signals only the child; new env vars not in `_isolation.LEAKY`; README has no C13/C14 entry | C13 | open |
| C14: a failed or cancelled step's estimate is in ai_usage but not in the transcript turn's cost; sear.py between-steps check still reads ai.spent(); measure the input estimator's bias from ai_reservation.est_input; refusal message not seen end to end in the UI (no test key) | C14 | open |
| "DCF share-unit cross-check by EPS" and "C10 open half" rows above: done in this round (EPS on fixtures; official values with the caveats listed) | — | done |
| Rest of C15 | C15 | done 2026-11-11 except the decision — (1) real PostgreSQL tests: run in CI on this round's code (run 42983799427, workflow_dispatch on `ca7dccf`): **Accounts SQL (PostgreSQL 16) passed**; (2) remote schema, read-only with the user's authorisation: same 8 migrations, all 52 function bodies identical to the repository, 10 tables with RLS and no policies, execute rights as written, sign-in parameters not logged (`log_statement = ddl`, `log_min_duration_statement = -1`) — `docs/account-vault-sync.md` §5; (3) recovery, sync conflicts and data scope documented there. Open: the machine-vs-account decision (§4) |
| CI run 42983799427 (`ca7dccf`, 2026-11-11): Desktop UI, Windows (worker, UI build, native shell), Worker with packs (Windows) and Accounts SQL passed; **Worker (Python 3.13, Ubuntu) failed 6 of 3804**, none in stage 3 code: `test_ai_exposure_watchlist.NseWatchList` ×3 (`vtable constructor failed: nse_fts` / `nse_pfts` on Linux) and `test_manifest_redact.RedactTest` ×3 (Windows path redaction asserted on Linux) — both from the G2 privacy work of another session | CI | open (owner: the G2 privacy session) |

## UI rewrite: modern look, dark + light themes — claimed 2026-11-11 (session "ui-rewrite", lead + sub-agents)

User request 2026-11-11: complete rewrite of the interface (cleaner, modern, dark and light themes, no feature lost),
after the user's reference captures; the Bloomberg-style themes (The Terminal / Alternative Terminal) are retired.
Contract: `docs/ui-design-system.md`; tokens: `apps/desktop/src/design/tokens.css`. **This session owns every file under
`apps/desktop/src` until the row below says done — other sessions: do not restyle there, and tell this session before
editing a UI file.** Test instance 1447 / 18147 (`test-uirw`).

| Item | Owner | Status |
|---|---|---|
| Foundation: tokens, base + kit CSS, panel chrome, shell (workspace tab strip + command row with favourite buttons, grey desk, free panels; panel "+" tabs removed), screen kit | ui-rewrite (wave 1) | done 2026-11-11 (not committed) |
| Function screens converted to the kit, both themes (120 modules); no `[data-theme]` selector, literal colour or legacy token left in `apps/desktop/src` outside `design/tokens.css` | ui-rewrite (wave 2) | done 2026-11-11 (not committed) — many screens seen only empty/with mocked data on the fixtures worker |
| New functions after the user's captures: `DOM`/`TAS` (orderbook.py, Hyperliquid perps only), `HRH`/`STAT` (retstats.py), `/api/logo/<ticker>` (logos.py) | ui-rewrite | done 2026-11-11 (not committed) — live Hyperliquid/brapi paths not seen in the UI |
| Checks | ui-rewrite | 2026-11-11: tsc clean, `node --run test` passes, build ok, boot JS 447.4 KB (budget ok; ASK now loads on demand from docview/tools), worker tests test_retstats/test_orderbook/test_logos + guard tests pass (166); full worker suite and Tauri window not run |
| Open after the rewrite: screens only seen empty on fixtures need a look with live data; DOM ask-side bar alignment; MOST help text (new view segment); `QNT` is an alias only (`:alias on`); `account.css` `.usr-bar .acct-*` rules now dead; map tiles still use an invert filter chosen in TS (KRNS, AIR/SHIP) | ui-rewrite | open |
| Dependency (CLAUDE.md §3 rule 5), approved by the user 2026-11-11: country flags from **flag-icons 7.6.0** (MIT), 39 SVGs copied into `apps/desktop/public/flags/` (no npm package) — emoji flags do not render on Windows and redrawing 39 flags is not worth it; plus company logos from the URL brapi already publishes (worker route `/api/logo/<ticker>`, nothing bundled). Record: `docs/dependencies.md` "UI assets" | ui-rewrite (uirw-assets) | done 2026-11-11 |

## Live TV (`TV`) — claimed 2026-11-11 (session "live-tv")

User request 2026-11-11 with two captures (settings view and player view). New files `apps/desktop/src/functions/tv.ts`
+ `tv.css`, worker `sidecar/src/personalbb_worker/livetv.py`; small appends to `app.py` ROUTE_MODULES, `ai_exposure.py`,
`sync.ts` (synced key `pbb.tv.channels`) and the Tauri CSP (`media-src` for HLS, `frame-src` for YouTube embeds).

| Item | Owner | Status |
|---|---|---|
| `TV`: user channels only (nothing bundled), up to 64, name + link; HLS `.m3u8` (WebView2 plays HLS natively, no hls.js), YouTube video, YouTube channel `@handle` stored as a handle and resolved to what is live at play time (`/api/tv/resolve`); picker + Manage channels; pop-out/resize come from the panel | live-tv | done 2026-11-11 (not committed) — tsc + `node --run test` + worker guard tests (114) + `test_livetv` pass; seen in a test instance (Edge 157 headless, both themes): `@SkyNews`/`@markets` resolve and play, an HLS test stream plays natively, add/reorder/save/picker work. **Not seen in the Tauri window**: the new CSP and YouTube embeds from `http://tauri.localhost` need a check in the built app |

## Focus quote widget (`FQ`) — claimed 2026-11-11 (session "focus-widget")

User request 2026-11-11 with a capture (ticker, price, % and change, nothing else, filling the widget). `FOCUS` is the
BCB survey, so the code is `FQ` (title "Focus"). Files: new `functions/focus.ts` + `focus.css`; small appends to
`types.ts` (FnDef.bare), `panels.ts` (bare class, no quote strip), `design/panel.css` (bare chrome).

| Item | Owner | Status |
|---|---|---|
| `FQ`: one ticker, last price, % and change as large as the panel allows (fit by measuring the text); title bar overlays the quote and fades in only under the pointer (FnDef.bare); ticker from the title bar / group link as any security function; refresh every 60 s | focus-widget | done 2026-11-11 (not committed) — tsc clean, `node --run test` passes; live check on an isolated worker 18153 / UI 1453 (NVDA US up in green, PETR4 down in red, title bar shows on hover and fades out, ticker change from the command line, linked panel followed; test dirs deleted). Not checked: light theme, very small panels |

## Settings: Appearance + Workspace customisation (user captures 2026-11-12) — claimed 2026-11-12 (session "settings-appearance")

User request 2026-11-12 with two captures (Appearance: widget style, font, widget tab colour, widget tab shape, colour
theme card; Workspace: double-click to fullscreen, snap windows to grid, grid size). Files: new
`apps/desktop/src/appearance.ts` + `appearance.css`, rows in `settingsdialog.ts` (Geral), fields in `state.ts`, one
hook in `design/theme.ts` (setTheme), drag/resize/dblclick hooks in `panels.ts`.

| Item | Owner | Status |
|---|---|---|
| Geral → Appearance (widget style Current/Quiet/Single sheet, font, widget tab colour, widget tab shape, colour theme presets + custom copies with colour editor) and Workspace (double-click to fullscreen, snap to grid, grid size) | settings-appearance | done 2026-11-12 — tsc clean, `node --run test` passes; checked on an isolated UI 1455 / worker 18155 (PROFILE=test, state/data `test-appearance`): every row renders and saves, widget style quiet/sheet, tab colour + shape on tabs only (panel tabs, page tabs, tab-like segments, Monitor watchlist tabs — chips/buttons untouched, per user), colour theme presets + fork-on-edit custom copy, double-click to fullscreen on/off, snap to grid lands on the grid while dragging/resizing. Not checked: the Tauri settings window → main window sync (storage event), light-base custom themes in depth |

## AI first: ASK redesign, then AI-built panels — claimed 2026-11-12 (session "ai-first", lead + sub-agents)

User request 2026-11-12: make the app "AI first" (inspirations: Rogo, Midas, Researchr) and revamp the ASK UI to fit
the current look (modern, minimal). Order chosen by the user: the redesign first. Files of phase 1:
`functions/ai.ts`, `ai.css`, `aichart.ts`, `sear.ts`, `sear.css`, `api.ts` (new `apiStream`). Test instance
1448 / 18148 (`test-askrd`, PROFILE=test, a throwaway Anthropic test key stored by this session under `PersonalBB-Dev/`).

| Item | What | Owner | Status |
|---|---|---|---|
| AF-0 | Shared NDJSON streaming client `api.apiStream` (ASK and SEAR each had their own loop) | ai-first | done 2026-11-12 (not committed) — `api.ts` + 2 tests in tests/api.test.ts |
| AF-1 | ASK redesign: composer-first home (no ASKB-style hero), step timeline per answer, numbered source chips, output canvas beside the thread on wide panels, kit components / token radii / SVG icons only | ai-first | done 2026-11-12 (not committed) — `ai.ts`, `ai.css`, `aichart.ts` (+ `.nb-*` moved to new `notebook.css`); tsc, `node --run test`, build and boot budget (478.4 KB) ok; live on 1448/18148 with a test key: home, thread, steps, citation chips, canvas with chart/table, `open_panel` with Undo, Stop, both themes, wide and narrow. Not seen: a failed data call, 3+ outputs in the canvas, settings/workflow sheets after the `.field`/`.sect` change, DOCS/NEWS AI buttons. Open: a stopped answer is not kept in the stored conversation (as before); `.ai-set-h` (MCP, XL) still underlined |
| AF-2 | SEAR brought into line (no "N)" rows or "<Pg Dn>" hint, SVG feedback icons, kit classes) | ai-first | done 2026-11-12 (not committed) — `sear.ts`, `sear.css`; one live query seen in both themes; Functions/Reference/FAQ tabs, number keys and the error state not exercised |
| AF-3 | AI panels: declarative panel spec (`build_panel` tool, worker validator, renderer, saved specs, Library) | ai-first | done 2026-11-12 (not committed) — contract `docs/ai-panels.md`; worker `aipanels.py` (spec, paths, resolve through ai.api_get / ai.run_sql on every render, tables `ai_panel` / `ai_panel_version`, 6 routes, all never for the model), `build_panel` output tool + panel attachment in ai.py, `ql.run(params=)` for `:sec`; UI `functions/aipanel.ts` (`AIP <id> [SEC]`, `AIP` Library), `embed.ts` (function host shared with RTN), ASK canvas item with Save / Open as panel / Edit with ASK. Tests: test_aipanels (18) + the whole worker suite, tsc, `node --run test`, boot budget 479.3 KB. Live on 1448/18148: build (13 calls, 64 s, US$ 0.59), save, open, edit by conversation (US$ 0.24), Library. Follow-up the same day: `scale` multiplier on kpi format / chart / table column (a 0.0839 fraction shows as 8.39%), a later draft of a thread offers "Save as new version" of the panel saved earlier in it, Library titles apply `{SEC}`; seen live: scaling through the model, `AIP <id> VALE3`, Edit with ASK from the Library (attachment chip), Save as new version, light theme, and through `/api/aipanel/render` a personal block (reason personal), a never route (refused) and a wrong key (shape, naming the keys). Open: the model still titles panels in Portuguese for an English question; a personal block not seen drawn in the UI with real data; no account sync |
| AF-4 | AI screens: whole workspaces from one prompt; "ask about this panel"; natural language on the command line | ai-first | done 2026-11-12 (not committed) — contract `docs/ai-screens.md`. Worker: `open_workspace` action tool in ai.py (1–8 panels, groups, layout preset, `{draft: true}` → `AIP DRAFT <conv> <draft>`), draft data route in aipanels.py (never for the model), `screen` attachments, context line asks for the question's language. UI: workspace chip in ASK (created as a tab, not switched to while answering; Open / Undo / Create again), `pbb:ask-workspace` block in main.ts, `AIP DRAFT` with Save in place, "Ask AI about this panel" in the panel menu (panels.ts `actionItems`), unknown multi-word command-line text → ASK (shell/search.ts). Tests: test_aiscreens (15), whole worker suite 4,044 OK, tsc, `node --run test`, boot budget 482.4 KB. Live on 1448/18148: command-line text → ASK → workspace of 3 functions + draft panel (49 s, US$ 0.35) → Open; ask about a panel (slot attachment, read_panel, 5 s, US$ 0.006). Not seen live: Undo / Create again, Save on a draft inside a workspace, a deleted conversation's draft, light theme (fixtures only) |
| AF-1..4 | committed and pushed 2026-11-12 as `b53fe55` (private index, this session's hunks only; the tree was tested from `git archive`) | ai-first | done |
| AF-5.0 | Cost foundations (user decisions 2026-11-12: relax the worst-case rule for stopped answers; declare what is sent to Anthropic and ask for consent) | ai-first | done 2026-11-12 — (A) an interrupted stream is booked at what was streamed (`aibudget._streamed`: reported input + streamed or reported output, never below 150 tokens/s since message_start for hidden reasoning, + 25 % margin, capped at the reservation); (B) `background` feature class (off by default, own daily allowance), run ceilings (`ai.Run`), `aibudget.quote`, settings `background_enabled` / `background_usd` / `report_usd`; (C) thread compaction above 60k estimated tokens (one call to the cheapest model, feature `compact`, UI transcript untouched); (D) consent gate: no model call before `POST /api/ai/consent`, HTTP 403 `consent_required`, consent card + Privacy and cost-limit rows in ASK. docs/ask-cost.md. Tests: test_ai_af5 (20), test_ai_budget (47), whole suite 4,067 with one admission timing test failing under load and passing alone. Live on 1448/18148: card → agree → send; withdraw; Optimize and SEAR blocked without consent; a question cut after 9 s booked US$ 0.14 for the interrupted call (its reservation was US$ 2.13). Not seen live: compaction (needs a 60k-token thread), background calls and run ceilings (no caller yet) |
| AF-5.1 | Memory: notes the assistant proposes and the user confirms, listed in Settings | ai-first | planned |
| AF-5.2 | Deep research reports: specialist passes + synthesis, in-app report in the Library (user decision: PDF export is for the future), per-report ceiling | ai-first | planned |
| AF-5.3 | Plain-English columns: formula columns first (deterministic after one call), judgement columns later | ai-first | planned |
| AF-5.4 | Watchers: filing digests and scheduled runs into the alerts inbox, own allowance, separate consent | ai-first | planned |
