# KRNS AI — plan of 2026-11-17 (annotated)

Lead session: `krns-ai-2` (this file is its plan and its contract with the sub-agents). Source of the list: the
user's 20 "AI research solutions" checked against the app on 2026-11-17 (module docstrings and greps, not a run of
every screen). Status marks: **have** (nothing to build), **wave 1** (today, in progress), **wave 2** (next, no
decision needed), **waits** (needs a decision from the user first).

## 0. What the user asked (2026-11-17)

1. Write this plan down as a `.md` file.
2. The lead coordinates **Opus** sub-agents; they start with the easy features.
3. Meanwhile the lead itself revamps the `KRNS` screen and upgrades it.
4. The UI follows the new standard (`docs/ui-design-system.md`): minimal, dense with information, two themes.
5. Free to add what fits `KRNS` and the other AI panels.

## 1. The KRNS AI family

Greek names, one screen each, each in a tab of its own (`FnDef.ownTab`), header from `addonkit.addonTop()`.

| Code | Name | What it does | State |
|---|---|---|---|
| `KRNS` | Kronos | Dashboard: logistics (IMF PortWatch), macro cycle (CYCL), policy listener (Fed / ECB / Copom), topic news, trends | **revamped and upgraded 2026-11-17** (section 3) |
| `REIA` | Rhea | Hypothesis in plain words → HYPO spec (AI, on click) → event study | exists; **moved to the kit classes 2026-11-17** (buttons, fields, the horizon segment, tables) |
| `ERA` | Hera | Portfolios by the cycle phase known at the time, walk-forward back-test | exists; **moved to the kit classes 2026-11-17** |
| `THEMIS` | Themis | Accounting forensics: accruals, working capital, cash conversion, restated vs original, SCORE models; AI reading on click | **built 2026-11-17** (K-themis) |
| `ATHENA` | Athena | Investment-committee debate: bull, bear, rebuttals, a judge with a verdict and "what would change it" | **built 2026-11-17** (K-athena); never run against the paid API |
| `PLUTO` | Plutus | Quantamental rank: quality + value + momentum + revisions + low risk, sector-relative, every input shown | **built 2026-11-17** (K-pluto) |
| `ATLAS` | Atlas | Macro → equity map: which stocks and sectors move with rates, the dollar, oil, the cycle phase | **built 2026-11-17** (K-atlas) |
| `ARGOS` | Argus | Thesis monitor: reads filings, news and estimates against each active thesis | **built 2026-11-17** (signals without AI; the AI check behind the personal-data switch) |
| `HERMES` | Hermes | Morning brief of the KRNS dashboard | wave 1 as a button inside `KRNS`; inbox delivery is wave 2 |

Not add-ons (they extend existing screens):

| Feature | Where | State |
|---|---|---|
| DCF case → `.xlsx` model with live formulas | `DCF` screen, new worker module (stdlib zip + XML, no dependency) | **built 2026-11-17** (K-xlsx); not opened in Excel yet |
| Back-test validation: probabilistic and deflated Sharpe, minimum track record, PBO | `RBT` / `BT` screens, new worker module | **built 2026-11-17** (K-overfit) for `RBT`; PBO and a proper DSR wait on `rulebt.py` returning per-configuration series; `BT` not wired |

`PLUTO` is a screening rank. It is **not** the user's pre-registered quantamental model
(`docs/modelo-quantamental-v3.md`): it has no hold-out protocol and must not be read as evidence for or against it.

## 2. The 20 features against the app

| # | Feature | What exists | Gap | Plan |
|---|---|---|---|---|
| 01 | Equity research analyst | ASK, research reports with specialist passes (`aireports.py`) | PDF export (deferred by the user) | have |
| 02 | Financial modeling agent | `DCF`, Monte Carlo, reverse DCF, `WACC`, `MODL`, Excel formulas add-in (`xl.py`) | No generated workbook with formulas | **wave 1 (K-xlsx)** |
| 03 | Earnings intelligence | `EE`, `EEG`, `EM`, earnings move, `SURP`, filing digests | No call transcripts; no automatic post-result note | waits (D2: transcript provider); the post-result note is wave 2 |
| 04 | AI fundamental screener | `XSCR`, `TSCR`, `GEQS`, formula columns, question → QL (`aidocs.py`) | No one-step "describe a screen" | wave 2 |
| 05 | Competitive and industry | `COMP`, `RELSEC`, `GICS`, football field | No industry primer or supply-chain map | wave 2 |
| 06 | Thesis monitoring | `TESE` (price alerts), `DECI`, watchers (`aiwatch.py`) | Nothing reads a thesis against events; `inval_text` is stored, never watched | **waits (D1)** → `ARGOS` |
| 07 | Accounting and forensic | `SCORE` (Piotroski, Altman, Beneish, restated provenance) | No accrual / working-capital trends, no restatement diff, no reading of the notes | **wave 1 (K-themis)** |
| 08 | Committee debate | Bull and bear sections inside reports | No standalone debate with rebuttals and a verdict | **wave 1 (K-athena)** |
| 09 | Quant research copilot | ASK with SQL, notebook API, `REIA`, MCP bridge | — | have |
| 10 | Alpha factor discovery | `FACT` (fixed factors, point-in-time universe) | No test of a new signal: rank IC, decay, turnover | wave 2 (1–2 days) |
| 11 | Back-test validation | `BT`, `RBT` (walk-forward, Monte Carlo), `ALGO` | No overfitting statistics | **wave 1 (K-overfit)**; an AI critique of a result is wave 2 |
| 12 | ML forecasting | `FCST` (ETS, ARIMA, Theta), GARCH, `NOWC` | No ML models | waits (D3: scikit-learn or similar is a new dependency) |
| 13 | Portfolio optimisation and risk | `PORTOPT` (HRP, Black–Litterman), `RISK`, `SCEN`, `EXPO`, `ERA` | — | have |
| 14 | NLP and sentiment | `NSIG`, the KRNS lexicon, AI news brief | No sentiment score per ticker over time | wave 2 (lexicon first, AI optional) |
| 15 | Regime detection | `REGM` (HMM), `VOLS`, `RMAP`, `CYCL` | — | have |
| 16 | Quantamental ranking | The parts: `SCORE`, `COMP`, momentum, estimate revisions | No composite | **wave 1 (K-pluto)** |
| 17 | Event-driven research | `EVTS`, `HYPO` / `REIA`, `MNA`, `DVDCAL`, insiders, digests | No "new event → past analogues → typical move" card | wave 2 |
| 18 | Alternative data | `ALT`, PortWatch, vessels, aircraft, weather, `PRED`, `COTR` | No search / page-view trends | wave 2 (Wikipedia page views are free and official; Google Trends has no official API) |
| 19 | Macro-to-equity | `SCEN` betas (portfolio only), `ERA`, `CYCL` | No map from a macro signal to stocks outside the portfolio | **wave 1 (K-atlas)** |
| 20 | Research-to-portfolio | `TESE` conviction and target, `PLAN`, Black–Litterman, paper trading | Nothing turns theses into views and sizes | waits (D1: it reads personal data) |

The architecture sketch against the app: research interface = Tauri + TypeScript (not Next.js); orchestration = `ai.py`
tools, specialist passes, watchers (exists); quant engine = stdlib Python + Rust kernels (not pandas / scikit-learn);
storage = SQLite + FTS5 (no vector search); outputs = reports, signals, back-tests (the Excel model is wave 1).

## 3. Wave 1 — the lead's own work (`KRNS`)

### 3.1 Worker (`krns.py`)

| Item | What | Notes |
|---|---|---|
| U1 Copom minutes | The listener also reads the minutes (`cbank.h_copom_doc(…, "ata", n)`) | Today only the statement is read |
| U2 Tone history | One row per bank per day in a new table; chart of tone against the 2-year Treasury (Fed) and the policy rate; backfilled from every text the feeds still carry | New table → `schema.CATALOGUE`, `ai_exposure.TABLES` (public: derived from public texts) |
| U3 Redline | Latest statement against the previous one, sentence by sentence (`difflib`): added, removed, reworded, each scored by the lexicon; AI explanation on click | Route `GET /api/krns/redline`, `POST /api/krns/redline/ai` |
| U4 Did the tone work | Yield change 1, 5 and 20 days after hawkish and after dovish readings, with counts | Only where the history has enough dated readings; says so otherwise |
| U5 Brazil and chokepoints | Port groups for Brazil (all, Santos, Paranaguá, Itaqui); chokepoint transits (Suez, Panama, Hormuz, Bab el-Mandeb, Malacca) | PortWatch chokepoint service name to be confirmed live |
| U6 Brief (`HERMES`) | One AI call over the dashboard's public data: what changed, what to watch; cached per day and language | On click, inside the daily ceiling; inbox delivery is wave 2 |
| U7 PortWatch rate limit | The IMF service answered `429 Too many requests` on 2026-11-17 with five parallel queries | Serialise the queries, back off, serve the last good answer marked stale |

### 3.2 Screen (`krns.ts`, `krns.css`)

Today: a full-bleed map with cards floating on it; most of the window is empty ocean, the signals sit in corners.
New layout, same data plus the upgrades, nothing removed:

- **One header line**: name, family tag, views as a segmented control (Overview · Logistics · Policy · Cycle · News),
  source badges with their age, `✦ Brief`, a menu (layers, refresh, method, the other family screens).
- **Signal strip** (always visible): one compact tile per signal — Fed, ECB and Copom tone; China, US West Coast and
  Brazil port calls; chokepoints; WTI; US jobs; industry; cycle breadth. Value, change, sparkline; a click opens the
  view or the function behind it.
- **Overview**: logistics table (region × vessel type: 7-day mean, change against the 28 days before, sparkline),
  the map at a useful size, the policy feed and headlines, the cycle table.
- **Logistics**: the full map with the lane, ports, routes, insets, AIS and the demo layer (still labelled
  FICTITIOUS), the chokepoint table.
- **Policy**: tone tiles per bank, tone history against yields, the redline, the reading list with evidence
  sentences and the AI reading.
- **Cycle** and **News**: the tables and cards that exist today, in the kit's table and card classes.

`REIA` and `ERA` keep their content. Their private copies of buttons, fields, selects and tables (`adn-btn`, `adn-in`,
`adn-sel`, `adn-ta`, `adn-tbl`) were replaced by the kit's `.btn`, `.field`, `.seg` and `table.grid`, and those rules
were deleted from `addon.css`. The cards and KPI tiles keep the family's own `adn-card` / `adn-kpi`: they are denser
than the kit's `.card` / `.kpi`, and the four new screens use them too. The top strip of all six add-ons now carries a
family switcher (`addonkit.familyNav`: KRNS, REIA, ERA, ATLAS, PLUTO, THEMIS, ATHENA; the current one marked). The "Recognizing data…" waveform of the first version was removed (a permanent animation loop, decoration only).

## 4. Wave 1 — the agents (Opus)

Rules for every agent (also in each brief): `repo/CLAUDE.md` section 1 in full (never the real
`%LOCALAPPDATA%\PersonalBB`; Python that imports `personalbb_worker` only through `scripts/pbb_sandbox.py`; never
ports 1420 / 18100; keys never printed); no new dependency of any kind; **new files only** plus the existing files the
brief names; no edit to shared files (`app.py`, `ai_exposure.py`, `schema.py`, `manifest.py`, `sources_inventory.py`,
`BACKLOG.md`, `design/*`, `addonkit.ts`, `addon.css`, `command.ts`, `README`) — the agent reports the exact lines and
the lead wires them; no servers; no git writes; AI calls follow `krns.h_listener_ai` (key, consent, budget,
structured output, cache, `{"disabled": reason}`) and send **public data only**.

| Agent | Delivers | Own files |
|---|---|---|
| K-themis | `THEMIS`: `GET /api/forensic/<ticker>`, `POST /api/forensic/ai` | `forensic.py`, `tests/test_forensic.py`, `functions/themis.ts`, `themis.css` |
| K-athena | `ATHENA`: `POST /api/debate/run`, `GET /api/debate/<ticker>` (last run) | `debate.py`, `tests/test_debate.py`, `functions/athena.ts`, `athena.css` |
| K-pluto | `PLUTO`: `GET /api/qrank` (preset universes), optional AI note per row | `qrank.py`, `tests/test_qrank.py`, `functions/pluto.ts`, `pluto.css` |
| K-atlas | `ATLAS`: `GET /api/atlas` (betas to macro factors, behaviour by cycle phase) | `atlas.py`, `tests/test_atlas.py`, `functions/atlas.ts`, `atlas.css` |
| K-xlsx | DCF → `.xlsx` with formulas | `xlsxw.py`, `dcfxlsx.py`, `tests/test_xlsxw.py`, `tests/test_dcfxlsx.py`; a button in the DCF screen file |
| K-overfit | PSR, deflated Sharpe, minimum track record, PBO | `overfit.py`, `tests/test_overfit.py`; a block in the `RBT` / `BT` screen files |

The lead then: wires routes and registries, restarts the test worker (`worker-test-krnsai`, 18140; UI 1440), runs the
full unit suite and `tsc`, looks at every screen in both themes, sends problems back to the agent that owns the file.

## 5. Decisions that are the user's

| # | Decision | Blocks |
|---|---|---|
| D1 | May the assistant read thesis text (personal data) for a monitor and for sizing? Reports never read personal data today | `ARGOS` (06), research-to-portfolio (20) |
| D2 | A provider for earnings-call transcripts (likely keyed or paid) | 03 |
| D3 | A machine-learning dependency (scikit-learn or similar: size, licence, packs) | 12 |
| D4 | Vector search (embeddings need a provider or a local model) | better retrieval for 05, 07, 17 |

### Decided 2026-11-17 (the user: "decide it all for me"; the lead chose)

| # | Choice | Why |
|---|---|---|
| D1 | **Yes, behind the switch that already exists.** `ARGOS` may read thesis text only when ASK → Ajustes "personal data" is on; off, it says so and reads nothing. No new switch, nothing personal in reports or debates | The app already has one consent for personal data; a second path around it would be the risk |
| D2 | **No transcript provider for now.** The post-result note is built from what the terminal already has: CVM / SEC result filings, the release, estimates and the price reaction | A keyed or paid feed is a recurring cost and a new source to maintain; the filings cover the numbers. Revisit if the note proves thin without management's words |
| D3 | **No machine-learning library.** Item 12 is dropped from the plan; ranking stays the transparent z-score composite of `PLUTO` | A new dependency needs the user's explicit yes for a named library (CLAUDE.md §3), and a black-box score is against what `PLUTO` shows on screen |
| D4 | **No vector search.** Where text search is needed, SQLite FTS5 (already in the Python build) | No dependency, no embeddings to pay for or store, and the corpus (filings, news, notes of one user) is small |

## 6. Wave 2 (no decision needed)

One-step "describe a screen" (04); post-result earnings note from filings (03); sentiment per ticker over time (14);
event analogues card (17); factor-test bench with rank IC, decay and turnover (10); AI critique of a back-test (11);
Wikipedia page views as an attention series (18); industry primer (05); `HERMES` delivered to the watcher inbox;
Bank of England and Bank of Japan in the listener.

## 7. Log

| Date | Entry |
|---|---|
| 2026-11-17 | Plan written; BACKLOG section claimed; test instance `test-krnsai` (1440 / 18140) started; six agents briefed |
| 2026-11-17 | The user asked for low CPU use mid-run: the agents were told to stop type checks, headless browsers and test suites; the lead ran every later check one at a time |
| 2026-11-17 | All six agents delivered. The lead wired `app.py`, `ai_exposure.py`, `schema.py` and the AI-feature list (`test_ai_budget`, `docs/ask-cost.md`). `KRNS`: worker `krnsx.py` (U2–U6), edits to `krns.py` (U1, U5 Brazil, U7), screen rewritten |
| 2026-11-17 | Checked: `tsc --noEmit` clean; the guards (`test_ai_exposure`, `test_schema_catalogue`, `test_manifest_flows`, `test_sources_inventory`, `test_ai_budget`) and the new modules' tests green (186 tests in 8 modules); `KRNS` Overview, Logistics and Policy, `ATLAS`, `THEMIS` and `PLUTO` seen with live data, `ATHENA` seen empty, on 1440. **Not run:** the full unit suite (held for the CPU request), every paid AI call (no test key), the DCF workbook in Excel, the `RBT` block by the lead, the `KRNS` Cycle and News views and the narrow layouts |
| 2026-11-17 | IMF PortWatch: its request quota (shared by all its users) was exhausted for long stretches, and `Daily_Ports_Data` and `Daily_Chokepoints_Data` answered `499 Token Required` while the country table stayed open. Port-set groups (US West Coast, Shanghai…) and the chokepoints therefore show that message; chokepoints were verified only with stubbed rows (field names confirmed against the service's public metadata). Brazil ships as the country total; Santos, Paranaguá and Itaqui were not added (their port ids could not be looked up) |
| 2026-11-17 | Second pass (after the user said to resume). `REIA` and `ERA` moved to the kit classes; `addon.css` lost its private button, field and table rules; `addonkit.familyNav` puts a family switcher on the top strip of the six add-ons. `KRNS` News: the other topics now show as headline columns under the selected topic's cards. `KRNS` Cycle: the source's notes (a country without CLI data, a missing FRED key) show under the table instead of a silently short table. `THEMIS`: the flags header says how many years it counts |
| 2026-11-17 | Full unit suite run once, as one below-normal-priority process: 4372 tests in 266 s, 56 skipped, 1 failure, 1 error. The failure was ours and is fixed: `test_snapshots_apidoc` could not build an example path for `GET /api/debate/run/<id>` (the handler's parameter is now `debate_id`, with an example in `apidoc.EXAMPLE`); `test_snapshots_apidoc` and `test_debate` pass again. The error is not from this work: `test_optstrat.FixtureRouteTest.test_every_template [iron_condor]` finds no put wing for the DEMO3 fixture's nearest expiry (2026-11-19, two days away), in code this work did not touch. `tsc --noEmit` clean after the last edit. Seen on 1440: `REIA` (dark, one example run), `ERA` (light, pt), `KRNS` Cycle (dark; only Brazil, the test worker has no FRED test key) and News (light). Still not run: every paid AI call, the DCF workbook in Excel, the narrow layouts, chokepoints with real rows |
| 2026-11-17 | Review before the commit (two read-only reviewers, worker and UI). Fixed: `debate.py` deadlocked on the first debate of a fresh worker (`_save` held a plain lock and `_db` took it again; now re-entrant); `GET /api/krns/tone` started the statement backfill on any read, so the assistant could start it — it now starts only with `backfill=1`, which `ai_exposure` treats as a job; `overfit.pbo_cscv` bounds the work of one request (`PBO_WORK`); `optstrat` no longer fails when no strike with room has a delta; `ATHENA` no longer leaves the Debate button disabled after opening another debate, and follows a running one on reopen; the `KRNS` menu is attached to the page body (inside the panel it opened displaced and clipped); `PLUTO` AI notes belong to the ranking on screen (its weights; dropped on a new ranking); `THEMIS` year-table cells open by keyboard. Left as is: the ECB 2-year series is cached per window length, the tone tile's "30d" counts entries rather than calendar days, raw English status words in `ATHENA` / `THEMIS`, and two duplicate requests when jumping to Policy |
| 2026-11-17 | The user allowed a few dollars of testing. On the test worker (18140, its own test key), one call each: `KRNS` brief (US$0.001) and redline explanation (US$0.001), `THEMIS` reading (US$0.03), `PLUTO` note (US$0.001), one full `ATHENA` debate on PETR4 (US$0.32, five passes, verdict balanced 55) — US$0.36 in all, every call answered with the expected shape; the debate was the first on a fresh worker, so the deadlock fix held. The DCF workbook opened in Excel by automation: 5 sheets, 221 formulas, no error cell after a full recalculation. Found and fixed: the debate pack gave every route an equal share, so cash flow, net debt and payout were missing and both sides said so — statements, scores, dividends and estimates now take three facts a round (`HEAVY_ROUTES`, 400 facts); `ATHENA` progress labels ran together and the strip overflowed its header in a narrow panel; the verdict badge was stretched by the KPI label rule. Not re-run after the pack change (it would cost another debate) |
| 2026-11-17 | `ARGOS` built (decision D1): worker `argos.py` — a monitor without AI (signals per open thesis of TESE from its own fields, the closes SALT reads, and the ticker's news and filings since the thesis was last edited or checked; attention = the sum of the signals' weights) and an AI check of one thesis on a click, which refuses and sends nothing unless ASK's "personal data" switch is on. The model answers intact / strengthened / weakened / broken / unclear, whether the written invalidation condition looks met, and points for and against that must cite numbered evidence; a citation of an unknown id is dropped and a point left without one is marked unsupported. Routes and the kv namespace are classified personal. 14 tests; guards green. On the test worker with three sample theses: the monitor ranked them as expected, the check refused with the switch off, and one paid check (US$0.02) answered "unclear" for the right reason (only filing titles are visible). Limits: it reads headlines and filing titles, not the documents; a thesis edited within the same second as its check is not flagged as edited |
| 2026-11-17 | The user's standing instruction: write in Rust what can be written in Rust (speed, weight). The repo's mechanism is `sidecar/native` (PyO3 twins, bit-identical, Python stays the reference and the fallback). An Opus high-effort agent (K-rust) was given the wave's modules to profile and port (`overfit` PBO first, `atlas` regressions, `qrank` scoring; the small ones only if they win after the list conversion), then the bench kernel and `RBT` per-configuration results. Its result is logged in BACKLOG N04 |
| 2026-11-17 | `BENCH` built (item 10): worker `factorbench.py` on the cross-sections FACT builds — eight signals oriented higher-is-better, rank IC per month (Spearman, average ranks), IC decay over 1, 3, 6 and 12 months, quantile portfolios and monotonicity, top and bottom turnover, long−short gross and net of costs, and the overfitting block where every signal tested is a trial (PSR, deflated Sharpe with the variance of the trial Sharpes measured, PBO over the months × signals matrix). 14 tests. On the test worker (TODAY, 10 years, 100 stocks): 120 months, 134 s cold, cached after; the best gross Sharpe (SIZE, 0.86) keeps a deflated Sharpe of 71% and momentum's PSR of 96% deflates to 36%, PBO 28%. Not run: PIT mode. The loader repeats the sequence of `factors.panel` (that file had another session's uncommitted edits, so it was not refactored) |
| 2026-11-17 | Closing pass. BoE and BoJ wired: four stale `test_krnsx` assertions updated (the two banks are valid now), source inventory entries present, KRNS bank chips and copy list five banks. Tone tile: the "30d" change now looks 30 calendar days back (it indexed 31 observations). HERMES' scheduled AI brief is booked in the background allowance (`krnsx.h_brief` forwards `feature_class`). PortWatch: a live check found `Daily_Ports_Data`, `Daily_Chokepoints_Data` and the country table answering again (the `499` of this morning is gone), but with intermittent `400 Invalid query parameters` on valid queries, so `_pw_query` retries a 400 twice before failing; no replacement tables were built because none is needed while these answer. Brazilian port sets are possible after all: groups `SSZ` (Santos) and `BRP` (Santos, Itaguaí, Rio Grande, Itaqui, Suape, Pecém) and a selector on the Brazil card. Not looked at on screen: DELPHI, HERMES, RBT critique |
