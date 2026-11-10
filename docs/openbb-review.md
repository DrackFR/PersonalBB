# OpenBB review (ODP 5.0.0 / openbb-core 2.0.1, 2026-11-09)

What PersonalBB can take from the **Open Data Platform by OpenBB** and its satellite repos. Sources read (code only, nothing
executed): `Desktop\TerminalSources\OpenBB-ODP` (identical copy: `OpenBB-openbb-v5.0.0`), plus `OpenBB-backends-for-openbb`,
`OpenBB-agents-for-openbb`, `OpenBB-openbb-ai` (cloned 2026-11-09). Detail and file references live in
`docs/openbb-research/` (four notes, ~28k words): `openbb-core-architecture.md`, `openbb-providers.md`,
`openbb-extensions-analytics.md`, `openbb-integration-ux.md`.

**Licence:** ODP and its desktop are Apache-2.0; the three satellite repos are MIT. Reuse with attribution is allowed
(unlike Fincept's AGPL). **The satellite repos were archived on 2026-10-01** (read-only; still cloneable).
`github.com/openbq-org/OpenBB` serves the same ODP README (75.3k stars) — who owns that org is **not verified**.

## 1. The short answer

OpenBB is **not a data win for a Brazil-first terminal**: this ODP build has only 17 official/free providers
(bls, cboe, cftc, deribit, ecb, eia, famafrench, federal_reserve, finra, fred, government_us, imf, jodi, nasdaq, oecd, sec,
tmx), no yfinance/FMP/Polygon, nothing for Brazil, and 51 of its 175 provider-backed commands have no provider here at all.
PersonalBB is already ahead on Brazil (CVM, B3, DI1, Copom, Focus, Tesouro, DU/252 options), point-in-time data, as-filed
documents with hash stamps, vintages, snapshots, circuit breakers and a nightly canary.

The gains are in three places:

1. **~10 free US/global datasets** PersonalBB lacks (SEC 13F and Form 4, CFTC COT screen, Fama-French, USDA PSD, NY Fed
   markets, Treasury auctions…) — §3.
2. **~20 studies and quant diagnostics** (more chart studies, Hurst, normality tests, range-based vol estimators, a technical
   screen, a regression workbench) — §4.
3. **Architecture ideas**: one route/field metadata catalogue, an exposure policy shared by ASK and an MCP server, workflow
   templates and scriptable routines, a per-stage connector contract test — §5.

Wholesale adoption (embedding `openbb` as a second backend) is **not recommended**; see §6.

## 2. What the satellite repos are (and are not)

| Repo | What it is | Use for PersonalBB |
|---|---|---|
| `backends-for-openbb` | Examples of REST backends that feed OpenBB **Workspace** (hosted UI at pro.openbb.co) through `widgets.json` / `apps.json` | Only if PersonalBB should appear *inside* Workspace. As a pattern: widgets that describe their own params, groups that link widgets |
| `agents-for-openbb` | 15 example agents (streaming, reasoning steps, citations, charts/tables, PDF, MCP tools, dynamic skills) | Pattern source for `ASK`: follow-up prompt suggestions, "save this thread as a reusable skill", citations on tables |
| `openbb-ai` | SDK: SSE message models, `QueryRequest`, helpers (`reasoning_step`, `cite`, `table`, `chart`, `prompt_suggestions`) | Protocol for Workspace agents only; PersonalBB's own ASK already streams tool events and source chips |

## 3. Data gaps (verified against this repo unless marked)

Every row below was grepped in `sidecar/src` and `apps/desktop/src`. Effort: S ≈ a day, M = a few days, L = a week+.
"Dep" = needs a third-party package (only relevant if the stdlib-only rule is relaxed, §6).

| # | Gap | Evidence in repo | Source (all keyless unless noted) | Effort | Dep |
|---|---|---|---|---|---|
| 1 | **SEC 13F-HR holdings**: by manager and "who holds this ticker" | `holders.py:20,323` says 13F "is not the full list"; BACKLOG says "not free". **Both wrong**: 13F tables are free on EDGAR (OpenBB parses the XML) | EDGAR 13F data-set zips (HTTP Range works with `urllib`) | M | none |
| 2 | **US Form 4 insiders** | `INS` is brapi/CVM only (`insiders.py`) | EDGAR Form 4 XML | M | none |
| 3 | **COT positioning screen** (percentile of net position, extremes, movers; BRL, soy, sugar, coffee, corn, cattle, OJ) | `sources/cftc.py` and `CFTC:` series exist; no function uses them; `COT` is already the quote-table mnemonic → pick another name | CFTC Socrata (data layer done) | S | none |
| 4 | **Fama-French factors** (US, Developed, Emerging, 5F, MOM) for FACT/FCTR | no match in worker | Kenneth French library zip/CSV | S | none |
| 5 | **USDA PSD** supply/demand by country (soy, corn, sugar, coffee, beef: Brazil) | no PSD source | USDA FAS (undocumented handlers → cache + canary) | M | none |
| 6 | **NY Fed markets**: SOFR percentiles, RRP, SOMA, primary dealers | `sources/nyfed.py` is the ACM term-premium workbook only | markets.newyorkfed.org JSON API | S–M | none |
| 7 | **Treasury auctions** (US via FiscalData; Tesouro Nacional auctions as the BR analogue) | no auction source (`yahoo.py` match is unrelated) | FiscalData, Tesouro Transparente (already a source) | S–M | none |
| 8 | **Cboe US option chains + VX curve** | `OPT/IVS/HIVG` B3-only; already Fincept #3/#4 | `cdn.cboe.com` delayed-quote JSON | M + S | none |
| 9 | EIA dashboard (STEO, weekly petroleum, gas storage, Brazil int'l) | `EIA:` series only | EIA API v2 (key; already in SOURCES) | S–M | none |
| 10 | FINRA ATS weekly volume / consolidated short interest for BR ADRs | `finra.py` has `short_interest` only | FINRA Query API | S | none |
| 11 | Fed nowcast pack: GDPNow, GSCPI, NFCI, Cleveland nowcast, SEP, Empire/Philly | `NOWC` is BR IBC-Br | mostly FRED ids; GSCPI and Cleveland are files | S–M | none |
| 12 | SEC N-PORT/N-MFP (ETF/fund look-through, "which ETFs hold X") | none | EDGAR | M–L | none |
| 13 | IMF SDMX 3.0 (direction of trade, BoP, PortWatch chokepoints) | DBnomics mirrors much of IMF already; check the IMF connector is not on the legacy host | `api.imf.org` | M | none |
| 14 | Deribit options/DVOL/funding; JODI Brazil oil & gas | none | Deribit public API; JODI files | S + M | none |
| 15 | FINRA TRACE for BR USD bonds | none; needs XSRF handshake, fragile | FINRA | M–L | none |

**Skip:** TMX (needs browser impersonation), the Nasdaq `api.nasdaq.com` scrape (anti-bot, fragile), Congress/USAspending/FFIEC.

**Correct these docs when #1 lands:** README "13F not free", `holders.py` docstring, `docs/analise-e-roadmap-2026-11.md` §1.3
(which already says the 13F data sets are free — BACKLOG and README contradict it).

## 4. Analytics and UI gaps

PersonalBB already has what OpenBB's `quantitative`/`econometrics` have in many places: ADF + Engle–Granger (`pairs.py`),
Ljung–Box and KPSS (`forecast.py`), GARCH, HMM regimes, event studies, optimiser, VaR/ES, Brinson. Verified gaps:

| # | Gap | Evidence | Effort | Notes |
|---|---|---|---|---|
| 1 | **More CHART studies**. CHART has 13 (MA, EMA, BB, VWAP, ICHI, VAP, GARCH, RSI, MACD, STOCH, ADX, ATR, OBV). Missing: Keltner, Donchian, Supertrend, PSAR, CCI, Williams %R, MFI, CMF, Aroon, Vortex, TRIX, KST, StochRSI, ROC, KAMA, PPO, pivots, auto-Fibonacci | `studies.ts` (the sub-agent said ~35 missing; ~20 is accurate) | S each, in TS | Already Fincept #7 — do once. OpenBB delegates to `pandas_ta`, so formulas must come from definitions, not their code |
| 2 | **Technical-condition screen** (`sma50 crossed_above sma200`, `made_high 52w`) mixed with fundamental formulas | `screen.py` has no technical operators | M | |
| 3 | **Signal/event layer**: crossovers, breakouts, divergences, candle patterns → chart markers, W columns, SALT rules | none | M | |
| 4 | **Stationarity & memory panel**: Hurst, normality battery (Jarque–Bera, D'Agostino, Shapiro–Wilk) | no Hurst, no Jarque–Bera anywhere in the worker | S–M | |
| 5 | **Range-based realised-vol estimators** (Parkinson, Garman–Klass, Rogers–Satchell, Yang–Zhang) in `VCON/HIVG` | `volcones.py` is close-to-close only | S | |
| 6 | **Regression workbench** (`REG`) on any SERIES/CALC ids with robust errors and diagnostics (DW, Breusch–Godfrey/Pagan, White, VIF) | none | M–L | Dependency-sensitive (§6) |
| 7 | Better `PAIR`: MacKinnon critical values, Granger causality, optionally Johansen | `pairs.py` uses ADF tables | M | Johansen is the one that wants `statsmodels` |
| 8 | Factor risk decomposition / rolling betas with t-stats using BR factors | partially in FACT/FCTR | M | |
| 9 | Unusual options activity for B3 | `OPT` shows OI | S | Fincept #1 overlaps |

**Methodology pitfalls found in OpenBB's code — do not copy these:** Hurst and stationarity tests on raw prices by default;
two inconsistent Sortino definitions; Yang–Zhang without mean subtraction; Hodges–Tompkins using whole-series n;
Engle–Granger with plain ADF p-values (over-rejects); RRG z-scored over the full history; Fibonacci level 0.235 (not 0.236);
`sharpe_ratio` always annualised with 252.

## 5. Architecture ideas

| # | Idea (OpenBB source) | PersonalBB today | Adoption | Effort / value |
|---|---|---|---|---|
| A | **One metadata record per route/function**: typed columns with units (`x-unit_measurement`), `chartDataType`, params, examples; serves UI, docs, ASK, MCP and a coverage test | `apidoc.py` introspects routes; `fields.py` (FLDS) has units per field but not per route | extend `apidoc`/FLDS into a catalogue; add a test that every route is described | M / H |
| B | **Default-deny exposure policy** shared by ASK and MCP | `ai.route_allowed` is a deny-list (`_NEVER`, `_PRIVATE`) | invert to an allow-list flag per route; ASK and MCP read the same flag | S / H |
| C | **MCP server over the worker API** (OpenBB: `FastMCP.from_fastapi`, opt-in discovery: `available_categories`, `search_tools`, `call_tool`; stdio/SSE/HTTP) | none | stdio bridge to `127.0.0.1:18100` with discovery + ~15–20 pinned tools; lets Claude Desktop/Code query the terminal. **Needs B and the UI↔worker token first**; portfolio data stays excluded; prompt-injection from news/filings must be treated as untrusted. Don't copy `install_skill` (lets clients write to disk) | M / H |
| D | **Workflow templates** (`apps.json`) + **scriptable routines** (`.openbb` files with `$VAR`, date keywords like `$LASTFRIDAY`, `foreach`, record/stop) | workspace recipes, saved workspaces | `.pbb` routines with B3-calendar date keywords, REC/STOP; ship recipes as shareable JSON. Don't copy the parser (drops lines containing `#`, two variable systems) | S–M / H |
| E | **Generalised link channels**: a group can carry any param (date range, country, series id), not only a ticker | colour groups A–F link the ticker | let a group carry a second param | M / M |
| F | **Per-stage connector contract** (`transform_query` → `extract` → `transform`, with a built-in `test()` asserting raw vs typed) | `net.py` single-flight, breakers, canary; fixtures mode | add a stage-split test helper for new connectors; recorded fixtures instead of VCR | S / M |
| G | **Error taxonomy → HTTP** (empty = 204, upstream key rejected = 502, validation = 422); partial-failure fan-out (return successes, fail only if all fail) | per-source `SourceError` | align status codes; adopt fan-out in multi-ticker routes | S / M |
| H | **Provenance envelope** on every result (provider, warnings, fetched_at, cache hit) | provenance exists in ASK (`provenance()`), not uniform | additive field | M / M |
| I | Stdlib **rate limiter** (SEC 10 req/s; `monotonic()` + `Lock`) and **key redaction** in logs | `net.py` pacing per source | copy the idea, needed for EDGAR 13F/Form 4 | S / M |
| J | ASK ideas from the agents repo: follow-up prompt suggestions, "save this thread as a skill/recipe", citations on tables | source chips exist | add prompt chips + save-as-recipe | S / M |
| K | Desktop/ops: updater with signed `latest.json`, cloud code signing (SSL.com eSigner), SBOM, tray + background refresh, log ring buffer + log window | roadmap lists signing and closed-app refresh | the desktop app itself is a tray control panel for conda envs — **your embedded-Python installer is stronger; borrow only these** | S–M / M–H |

**Not worth copying:** pydantic/FastAPI signature-rewriting and the entry-point monorepo (solves OpenBB's plug-in problem, not
yours); plaintext keys in `user_settings.json` (you have an E2E vault); the Workspace protocol and agent SDK unless you want
PersonalBB visible in pro.openbb.co.

## 6. The dependency question (pydantic, pandas…)

You said the stdlib-only rule can change. What it would and would not buy, given what exists:

- **Already works without deps:** 125 functions, 1700+ tests, ADF/GARCH/HMM/optimiser/DCF in stdlib. Rewriting them on pandas/numpy
  gains little and risks regressions.
- **Where a package genuinely pays:** `statsmodels` for Johansen and panel/GLS regression; `scipy` for distribution functions and
  normality tests (otherwise critical-value tables); `pydantic` for the catalogue/schema layer (§5 A, H) on **new** modules only.
  Chart indicators run in the **browser** (TypeScript), so `pandas_ta` does not help there.
- **Cost:** `scripts/package.ps1` must install wheels into the embedded Python 3.13 and hash-pin them; the installer grows
  (pandas+numpy+scipy+statsmodels is on the order of hundreds of MB — **estimate, not measured**); every worker start must
  tolerate a missing package; `sidecar/pyproject.toml` says "zero third-party runtime dependencies" and `repo/CLAUDE.md` §2 calls
  it a rule.
- **Recommendation:** keep the core stdlib; if you relax it, allow packages **only in optional modules** (REG, Johansen), imported
  lazily, with the function showing "needs analysis pack" when missing. That keeps the 125 functions and the installer unchanged.

## 7. Suggested order

1. **Quick wins, no deps (≈1–2 weeks):** COT screen (#3), Fama-French (#4), vol estimators (A5), Hurst + normality (A4), NY Fed markets (#6),
   Treasury/Tesouro auctions (#7), the ~20 chart studies (A1, one pass with Fincept #7).
2. **SEC pack (≈1 week):** rate limiter (I), Form 4 (#2), 13F (#1); fix the "13F not free" notes.
3. **Architecture (≈2 weeks):** exposure allow-list (B) → catalogue (A) → MCP stdio bridge (C); routines + recipes (D).
4. **Bigger:** technical screen and signal layer (A2–3), USDA PSD (#5), Cboe chains (#8), REG (A6, only if packages allowed).

## 8. What is verified and what is not

- **Verified here (grep/read in this repo):** the 13 chart studies; no Hurst/Jarque–Bera/Fama-French/auction code; `INS` has no US source; `holders.py` text; `nyfed.py` is ACM only; `cftc.py` has no function; `screen.py` has no technical operators; `volcones.py` is close-to-close; `route_allowed` is a deny-list.
- **Verified online:** the three satellite repos are archived (2026-10-01, MIT); `openbq-org/OpenBB` exists.
- **Not verified:** no upstream endpoint was called, so none of the data sources is confirmed live today; effort sizes are estimates; the installer-size figure is an estimate; the sub-agents' per-provider details come from reading OpenBB's code and may have gaps (e.g. their claim of ~35 missing studies was corrected to ~20).
- Nothing under `%LOCALAPPDATA%\PersonalBB` was touched; no Python importing `personalbb_worker` was run.

## 9. Agent capabilities (`agents-for-openbb` + `openbb-ai`, read 2026-11-09)

Read: all of `openbb_ai/models.py` and `helpers.py`; code of examples 38 (MCP tools), 39 (HTML artifacts), 99
(portfolio commentary); READMEs and key calls of 33, 36, 37, 40, 41, 42. Examples 30–35 were skimmed.

**What the protocol gives an agent.** The agent is a stateless HTTP service (`/agents.json` manifest + `/query` returning SSE).
The host (Workspace) sends the whole conversation, the widgets (primary = added by the user, secondary = on the dashboard,
extra = anywhere), workspace state, user options, URLs, and MCP tool definitions. The agent streams back:
`copilotMessageChunk`, `copilotStatusUpdate` (reasoning steps, INFO/WARNING/ERROR + details), `copilotPromptSuggestions`,
`copilotMessageArtifact` (table; chart: line/bar/scatter/pie/donut; HTML), `copilotCitationCollection` (widget/web/artifact
sources, optional PDF bounding boxes), and `copilotFunctionCall` — a **remote** call the *client* executes, then re-POSTs the
result: `get_widget_data`, `get_params_options`, `add_widget_to_dashboard`, `add_generative_widget`,
`update_widget_in_dashboard`, `manage_navigation_bar`, `assign_tasks_to_agents` (orchestration), `execute_agent_tool` (MCP),
`get_skill_content`, `save_skill`. The manifest also declares per-agent options (toggle/text/select) and `feedback: true`
(thumbs up/down with tags, comment, trace id sent to the agent's `/v1/feedback`).

**The examples are thin.** Each is a vanilla LLM call (OpenAI) around one protocol feature; the repo itself says the advanced
examples are "inspiration". The code that matters is the protocol, not the agents.

**PersonalBB's `ASK` is already ahead on the core:** a real tool-use loop on Claude (`api_get`, `run_sql`, `open_panel`,
`open_layout`, `suggest_command`, web search), numbered `[Tn]` citations with source/date chips, daily spend ceiling,
Normal/Fast/Deep modes, persisted conversations, attach, Optimize, Workflows, regenerate, screen actions with Undo,
`route_allowed` privacy gate. Verified in `ai.py` / `ai.ts`.

| # | OpenBB agent capability | PersonalBB today | Adoption | Effort / value |
|---|---|---|---|---|
| 1 | **Follow-up prompt suggestions** after each answer | `suggest_command` buttons open screens; no follow-up *question* chips | model returns 2–3 follow-ups (extra tool or trailing block); render as chips | S / M |
| 2 | **Inline chart/table artifacts** (typed: line/bar/scatter/pie) + "make a widget from this" | answers are markdown (`md()` renders tables); no charts in the thread | `show_chart` tool taking structured data only, drawn with the terminal's own chart code; "open as panel" button. **Do not accept raw HTML from the model** (example 39 does, and admits bypassing SDK validation): prompt injection from news/filings | M / H |
| 3 | **Feedback** (thumbs, tags, comment, trace id) | copy and regenerate only | store votes in the conversation store; later build an ASK regression set from downvoted answers; local only | S–M / M |
| 4 | **Dynamic skills**: lightweight catalogue → `get_skill_content` on demand; `save_skill` turns a thread into a reusable skill | Workflows are a fixed built-in list; the system prompt carries the full API + function catalogue every call (cached) | "Save this thread as a workflow" stored locally (synced by the encrypted settings sync); progressive disclosure for rarely used catalogue sections | S–M / H |
| 5 | **Workspace awareness** (primary vs secondary context; `get_widget_data`) | context is the active security + function + attached items | send the list of open panels (command, tickers, params) as secondary context, with attached items as primary; a `read_panel` call that re-runs the same route the panel shows. Respect `allow_portfolio` | M / H |
| 6 | **PDF citations with bounding boxes** (highlight the quoted passage) | DOCS viewer cites pages and jumps; no highlight (no bbox code in `docview.ts`/`aidocs.py`) | needs word coordinates: stdlib `pdftext.py` has none; options are pdf.js in the UI or `pdfplumber`/`pypdf` in an optional module (§6) | M–L / M |
| 7 | **MCP tools in the agent** (`tools` list + `execute_agent_tool`) | none: ASK only calls its own API | optional user-configured MCP servers (allow-listed tools, call shown to the user, results treated as untrusted data); complements the outbound MCP bridge (§5 C) | M / M |
| 8 | **Per-agent options** (`workspace_options`) | ASK settings dialog | already equivalent | — |
| 9 | Reasoning steps with INFO/WARNING/ERROR groups | `progress` and `tool` events | already equivalent | — |
| 10 | Orchestration (`assign_tasks_to_agents`), `manage_navigation_bar`, `add_generative_widget` | `open_layout` (≤4 screens); no multi-agent | skip orchestration; "generative widget" is what `REIA`/`HYPO` already do on click | — |
| 11 | SSE test helpers and recorded payloads (`openbb_ai/testing.py`, `testing/test_payloads`) | `test_ai.py`, `test_ai_actions.py`, `test_ai_cite.py` | add recorded multi-turn payloads for the tool loop if regressions appear | S / L |

**Order:** 1 and 3 (a day each), 4, 2, 5, then 7 and 6. Everything here is protocol *ideas*: the SDK itself targets Workspace
and needs pydantic, FastAPI and sse-starlette, so nothing is copied.
