# OpenBB-inspired features: implementation plan (2026-11-09)

Status: **plan only, nothing built (the user asked for the plan without starting it).** Decisions D1–D5 were answered on
2026-11-09 and are folded in below (§10). Source of the items: `docs/openbb-review.md` (gaps, evidence, effort) and
`docs/openbb-research/` (code-level notes). Effort: S ≈ a day, M = a few days, L = a week+. Item ids (`OB-x.y`) are for the
BACKLOG; every item is unclaimed until a session puts its name on it there.

## 0. Ground rules for every item

- **Safety (CLAUDE.md §1):** any Python that imports `personalbb_worker` runs through `scripts/pbb_sandbox.py`; unit tests
  keep the `_isolation` first import; dev servers only via `scripts/dev.ps1` / the `*-test-*` launch entries; the real
  `%LOCALAPPDATA%\PersonalBB` is read-only for Claude. **Sub-agent briefs must paste §1 and name their own
  `PersonalBB-Dev\state\test-<agent>` dir.** The new packs folder (§1) follows the same rule.
- **Definition of done for a function/connector** (the repo's habit): worker module + routes registered in `ROUTE_MODULES`;
  fixtures mode (`PERSONALBB_MODE=fixtures`) works; unit tests (recorded fixtures, no live calls); live check through the
  sandbox; FLDS rows; APIDOC text; `HELP <FN>` in pt and en; both themes (`--bb-*` tokens); `pnpm run smoke` and the
  boot-JS budget still pass; a nightly-canary entry for each new live source; BACKLOG row updated; README counts
  (functions, tests) updated by the session that lands it.
- **Shared files** (`app.py` ROUTE_MODULES, `connectors.py`, `functions/index.ts`, `command.ts`, `styles.css`, README,
  BACKLOG): re-read right before editing, append, never rewrite. New work goes in new files wherever possible.
- **Commits** only when asked, each starting `[skip ci]`.
- **Mnemonics below are proposals**; check them against the function registry for collisions first (`COT` is taken).

## 1. Phase 0: third-party libraries ("packs")

### 1.1 Decision (recorded in `repo/CLAUDE.md` §2–3 and `sidecar/pyproject.toml`)
Libraries such as pydantic, numpy, pandas, scipy and statsmodels are allowed. The user's requirement: **every new
dependency is installed with the product; the app checks whether it is already present and, if not, prompts the user to
install it.** The core and the existing 125 functions stay stdlib-only; libraries are used only by new modules.
Answers of 2026-11-09: **D1** the wheels are **bundled** in the installer; **D2** scipy and statsmodels are **included**;
**D3** indicators are **also computed in the worker**; **D4** the library meant was **matplotlib**; **D5** the **MCP bridge
is to be built**.

**Is matplotlib useful here? Yes, but only server-side.** The in-app charts (CHART, ASK `show_chart`) are drawn by the
TypeScript UI and stay that way. matplotlib earns its place where the worker must produce an *image*: chart PNGs returned
to Claude Desktop/Code by the MCP bridge (MCP tool results can carry images), PNG/PDF export of tear sheets and snapshots
(`TEAR`, `SNAP`), static figures for reports, and statsmodels diagnostic plots. It goes in its own optional pack `plots`
(headless `Agg` backend only, never `pyplot` GUI), so users who never export an image never need it.

### 1.2 What is true today (read from the repo)
- The installed app runs the **embeddable Python 3.13** (`scripts/package.ps1`). Its `python313._pth` is
  `python313.zip`, `.`, `..\sidecar`, with `#import site` commented out: **no site-packages, and `PYTHONPATH` is ignored**
  (Rust supervisor comment, `src-tauri/src/main.rs`). The embeddable distribution has no `pip`.
- A source checkout runs the user's **system `python`** with `PYTHONPATH=sidecar/src` (`dev.ps1`, supervisor debug branch).
- The installer is NSIS, per-user (`currentUser`), 11.7 MB; the worker and Python are Tauri resources.
- `sidecar/pyproject.toml` has `dependencies = []`; CI runs Python 3.13 on Ubuntu; tests are `unittest`.

### 1.3 Design
1. **Pack** = a named set of pinned wheels. Packs (D2 and D4 decided): `schema` (pydantic, pydantic-core, annotated-types,
   typing-extensions), `analysis` (numpy, pandas, scipy, statsmodels, patsy and their pure dependencies: python-dateutil,
   tzdata, six…) and `plots` (matplotlib with contourpy, cycler, fonttools, kiwisolver, pillow, pyparsing, packaging;
   requires `analysis`' numpy). Dependency closure is resolved by `pip download` at lock time, never by hand. Manifest
   `sidecar/packs/packs.json` (name, import names, version ranges, approx size, what it enables); hashes in
   `sidecar/packs/packs.lock` (pip requirements format with `--hash`). A dependency not in the lock does not ship.
2. **Wheelhouse in the installer.** `scripts/build-wheelhouse.ps1` runs `pip download --only-binary=:all: --require-hashes
   --python-version 3.13 --platform win_amd64` into `apps/desktop/src-tauri/wheelhouse/` (plus the `pip` wheel itself);
   `tauri.conf.json` bundles it as a resource and `package.ps1` verifies it (like the Python SHA-256 check). This is how
   dependencies "come with the product" and why installing works offline.
3. **Per-user packs folder**, outside the install dir (updates must not wipe it) and outside `state/data` (backups and sync
   untouched): `%LOCALAPPDATA%\PersonalBB\packs\cp313-win_amd64\<pack>\`, overridable with a new `PERSONALBB_PACKS_DIR`
   (tests, the sandbox and CI set it to a throwaway dir).
4. **Detection order** (`personalbb_worker/packs.py`): (a) already importable and version in range (source checkout with the
   user's own Python, macOS) via `importlib.util.find_spec` + `importlib.metadata`; (b) the packs folder; (c) otherwise
   `missing` (or `outdated` when the manifest range moved).
5. **Install is always user-confirmed.** `GET /api/packs` returns status per pack; `POST /api/packs/install {pack}` starts a
   background install and returns at once; progress via polling or the NDJSON stream pattern ASK already uses. The prompt
   shows pack name, libraries and versions, download/disk size, and source (bundled vs PyPI). Nothing installs silently
   and no worker thread waits for input.
6. **How it installs:** `python <pip.whl>/pip install --isolated --no-input --disable-pip-version-check --only-binary=:all:
   --require-hashes --no-deps --no-index --find-links <wheelhouse> --target <tmp>`, then verify by importing in a subprocess,
   then rename `<tmp>` to the pack folder (atomic; the old folder stays until the new one verifies). If there is no
   wheelhouse (source checkout, slim installer) the same command runs against PyPI after a second confirmation naming the
   host. Wheels only, never sdists, PyPI only, hashes from the lock.
7. **Activation in-process:** `packs.activate()` at worker start and after every install adds installed pack folders to
   `sys.path`, calls `importlib.invalidate_caches()` and `os.add_dll_directory()` for folders with DLLs. (Needed because
   the embedded interpreter ignores `PYTHONPATH`.)
8. **Use sites:** `packs.require("analysis")` inside the function that needs it; it raises `PackMissing(pack, size_mb)`. The
   route layer turns that into HTTP 424 `{"error": "pack_missing", "pack": …, "size_mb": …}`; ASK tools report it as a tool
   error ("pack not installed, ask the user"). In TypeScript a function declares `needs: ["analysis"]` in its `FnDef`; the
   panel shows an **install card** instead of calling the API, and `SOURCES` gets a **Packs** section (status, versions,
   Install / Update / Remove, disk used).
9. **Guards:** an AST test fails if any `personalbb_worker/*.py` imports a non-stdlib module at top level (allow-list:
   `sys.stdlib_module_names` + the package itself); a boot test imports every `ROUTE_MODULES` entry with the packs folder
   empty and import of the pack libraries blocked via `sys.meta_path`.
10. **Governance:** `docs/dependencies.md` lists library, version, licence (pydantic MIT; numpy, pandas, scipy, statsmodels
    BSD-3 — confirm at lock time), the function that needs it and why stdlib was not enough; the installer ships the
    licence texts; a CycloneDX SBOM is generated from the lock.
11. **Size.** *Estimates, not measured:* pydantic ≈ 3 MB, numpy ≈ 13, pandas ≈ 12, scipy ≈ 40, statsmodels ≈ 10, matplotlib
    and its dependencies ≈ 25 → roughly **105 MB of wheels on top of the 11.7 MB installer (≈ 115–120 MB)**, and about
    2–3× that on disk once a pack is unpacked. Because D1 bundles everything, the installer pays this even for users who
    never install a pack. The spike (OB-0.1) measures the real number; **if the installer would exceed 150 MB, move `plots`
    (and then `analysis`' scipy/statsmodels) to a separate optional download instead of the wheelhouse** — the install
    flow already supports a PyPI source, so this costs nothing in design.

### 1.4 Steps
| id | Step | Files | Effort |
|---|---|---|---|
| OB-0.1 | **Spike** (sandbox + `PersonalBB-Dev` only): run pip from its wheel under the embedded Python 3.13, install `schema`, `analysis` (numpy, pandas, scipy, statsmodels) and `plots` (matplotlib, `Agg` only) into temp `--target` dirs, import them through a `sys.path` insert, check DLL loading (scipy/numpy BLAS, matplotlib font cache location → must go to the packs/state dir, not the install dir), render one PNG, measure real wheel and unpacked sizes and cold-import times; produce the lock file and the installer-size number that decides the 150 MB threshold in §1.3 | scratch only | S |
| OB-0.2 | `packs.py` (status, activate, require, install, remove), `config.PACKS_DIR`, `packs.json`/`packs.lock`; unit tests with a tiny pure-Python wheel fixture and a fake wheelhouse | `packs.py`, `config.py`, `sidecar/packs/*`, `tests/test_packs.py` | M |
| OB-0.3 | Routes `/api/packs`, `/api/packs/install`, `/remove`; 424 mapping in `app.py`; `FnDef.needs`; install card; SOURCES "Packs" section (pt/en, both themes) | `packs.py`, `app.py`, `functions/sources.ts`, `panels.ts`, `types.ts` | M |
| OB-0.4 | Packaging: `build-wheelhouse.ps1`, `tauri.conf.json` resource, `package.ps1` verification and size report, NSIS licence page | `scripts/`, `src-tauri/` | M |
| OB-0.5 | Tests/CI: no-packs boot job + packs job; `pbb_sandbox.py` and `_isolation.py` set `PERSONALBB_PACKS_DIR`; AST top-level-import guard | `.github/workflows/ci.yml`, `scripts/pbb_sandbox.py`, `tests/_isolation.py`, `tests/test_no_toplevel_deps.py` | S |
| OB-0.6 | Docs: `docs/dependencies.md`; README badge ("stdlib only") and architecture text updated **when 0.2–0.4 land**; `.env.example` | docs | S |
| OB-0.7 | Dev ergonomics: `dev.ps1 packs [install|status]`, detection of the user's own Python packages, macOS path | `scripts/dev.ps1` | S |

**Acceptance:** on a clean Windows VM with no Python, install the app → open a function that needs `analysis` → install
card → Install works offline from the wheelhouse → the function runs; deleting the packs folder returns to the prompt;
the worker boots and all stdlib functions work with no packs; the full existing suite passes in the no-packs job.

## 2. Phase 1: data quick wins (stdlib, no packs; parallel-safe, each is new files + one route entry)

| id | Item | New/edited files (proposed) | Source (keyless) | Acceptance | Effort |
|---|---|---|---|---|---|
| OB-1.1 | **COT positioning screen** (percentile of net position, extremes at 15/85, weekly change, movers; BRL, soy, sugar, coffee, corn, cattle, OJ, rates, S&P) | `cotscreen.py`, `functions/cotscreen.ts`, `tests/test_cotscreen.py`; reuse `sources/cftc.py` | CFTC Socrata (already wired) | positioning index reproduces a hand-computed series; pt/en help; FLDS rows | S |
| OB-1.2 | **Fama-French factors** into FACT/FCTR (US, Developed, Emerging, 5F, MOM) | `sources/famafrench.py`, edits `factors.py`, `fctr.ts` | Kenneth French library zip/CSV | factors align to PTAX/BRL-adjusted returns documented; cached per file | S |
| OB-1.3 | **NY Fed markets**: SOFR percentiles, RRP, SOMA, primary dealers | `sources/nyfedmkts.py`, `nymkts.py`, small panel or `LIQ` tab | markets.newyorkfed.org JSON | values match the site for a fixed date | S–M |
| OB-1.4 | **Auctions**: US Treasury (FiscalData) and Tesouro Nacional (existing `tesouro_transparente.py`) | `auctions.py`, `functions/auctions.ts` | FiscalData, Tesouro Transparente | bid-to-cover and tail computed and checked | S–M |
| OB-1.5 | **Range-based realised vol** (Parkinson, Garman–Klass, Rogers–Satchell, Yang–Zhang with mean subtraction, Hodges–Tompkins with the correct n) in `VCON`/`HIVG` | edit `volcones.py`, `vol.ts` | own OHLC | unit tests vs closed-form examples; estimator picker | S |
| OB-1.6 | **Hurst (on returns) + normality battery** (Jarque–Bera, D'Agostino, Shapiro–Wilk if scipy later; JB/skew/kurtosis in stdlib now) as a "stats" tab on any series | `memorystats.py`, tab in `stats.ts` | own data | tests on simulated white noise / random walk / AR(1) | S–M |
| OB-1.7 | **US option chains + VX curve** (already Fincept #3/#4) | `sources/cboe.py`, `optionsus.py` | `cdn.cboe.com` delayed JSON | chain parses; 15-min delay labelled; personal-use note | M |
| OB-1.8 | EIA dashboard, USDA PSD (Brazil crops), Fed nowcast pack, FINRA ATS | one module each | EIA v2 (key), USDA FAS, FRED ids, FINRA | each with a canary; USDA handlers cached because undocumented | S–M each |

## 3. Phase 2: SEC pack (US ownership)

| id | Item | Files (proposed) | Notes | Effort |
|---|---|---|---|---|
| OB-2.1 | **Rate limiter** (SEC fair access 10 req/s, `monotonic()` + `Lock`) and log redaction of keys/tokens in `net.py` | `net.py`, `tests/test_net_ratelimit.py` | prerequisite for 2.2–2.4; SEC user agent already in the vault | S |
| OB-2.2 | **Form 4 insiders (US)** feeding `INS` | `sources/edgar_form4.py`, edit `insiders.py`, `insiders.ts` | parse XML; map roles; same aggregates as BR | M |
| OB-2.3 | **13F-HR**: holdings by manager and "who holds this ticker" | `sources/edgar13f.py`, `thirteenf.py`, `functions/holders13f.ts` | quarterly data-set zips via HTTP Range; **fix docs**: README/BACKLOG/`holders.py` say "13F not free" | M |
| OB-2.4 | N-PORT / N-MFP look-through ("which ETFs hold X") | later | after 2.3 | M–L |

## 4. Phase 3: studies and quant

| id | Item | Files | Notes | Effort |
|---|---|---|---|---|
| OB-3.1 | **~20 chart studies** (Keltner, Donchian, Supertrend, PSAR, CCI, Williams %R, MFI, CMF, Aroon, Vortex, TRIX, KST, StochRSI, ROC, KAMA, PPO, pivots, auto-Fibonacci…), one registry entry each | `indicators.ts`, `studies.ts`, tests | formulas from definitions (OpenBB delegates to `pandas_ta`); merges Fincept #7; **shared golden-vector JSON** used by TS and Python tests | S each |
| OB-3.2 | **Study/field registry**: one definition per study (id, params, bounds, outputs) shared by CHART, W columns, SCREEN, SALT, ASK, FLDS | `studies.ts`, `fields.py` | enabler for 3.3 | M |
| OB-3.3 | **Technical-condition screen + signal layer** (`crossed_above`, `made_high`, as-of date; chart markers, W columns, SALT rules) | `indicators.py` (Python port checked against the golden vectors), `screen.py`, `signals.ts` | decision D3: indicators computed in the worker for screening, in the browser for charting | M |
| OB-3.4 | **`REG` regression workbench** on any SERIES/CALC ids (OLS/GLS, robust SE, DW, Breusch–Godfrey/Pagan, White, VIF, rolling t-stats; panel regression later) | `regression.py`, `functions/reg.ts` | **needs `analysis` pack** (statsmodels); install card when missing; results checked against hand-computed or published examples | M–L |
| OB-3.5 | `PAIR`: MacKinnon critical values, Granger causality, **Johansen** (statsmodels, D2 = yes). Keep the existing stdlib ADF as the fallback when the pack is absent | edit `pairs.py` | the function keeps working without packs; the extra tests appear when `analysis` is installed | M |
| OB-3.7 | Normality with Shapiro–Wilk/Lilliefors and distribution fits (scipy) as extras of OB-1.6 | `memorystats.py` | optional, behind `packs.available("analysis")` | S |
| OB-3.6 | Factor risk decomposition and rolling betas with t-stats | edit `factors.py`, `fctr.ts` | | M |

**Do not copy OpenBB's methodology bugs** (listed in `openbb-review.md` §4).

## 5. Phase 4: architecture

| id | Item | Files | Order/notes | Effort |
|---|---|---|---|---|
| OB-4.1 | **Exposure allow-list**: each route carries `expose` (ask/mcp); `ai.route_allowed` becomes default-deny; a script tags today's allowed routes so behaviour is unchanged, and a test fails on any untagged new route | `app.py`, `ai.py`, `apidoc.py`, `tests/test_exposure.py` | first; prerequisite of 4.3 | S |
| OB-4.2 | **Route/field catalogue**: extend `apidoc` + FLDS with typed columns (`unit`, `chartType`), params, examples; one record serves UI, APIDOC, ASK tools and MCP; coverage test | `apidoc.py`, `fields.py` | pydantic optional (schema pack) | M |
| OB-4.0 | **UI↔worker token** (open item of `docs/analise-e-roadmap-2026-11.md`: fixed port 18100, no token today; only the Origin/Sec-Fetch guard exists): random per-session token created by the Tauri supervisor, required on every request, delivered to the UI and, through a per-user file readable only by the user, to the MCP bridge | `src-tauri/src/main.rs`, `app.py`, `api.ts` | prerequisite of 4.3; also closes the roadmap's local-process finding | S–M |
| OB-4.3 | **MCP server for PersonalBB** (decision D5 = build it). Details in §5.1 | `personalbb_worker/mcp_server.py`, `scripts/pbb_mcp.py`, `tests/test_mcp.py`, `docs/mcp.md` | **needs OB-4.0, OB-4.1, OB-4.2** | M–L |
| OB-4.7 | **Server-side chart images** with `plots` (matplotlib/Agg): `render_chart` for the MCP bridge, PNG/PDF export of `TEAR`/`SNAP`, report figures; themed with the same colours as the UI tokens | `chartimg.py`, routes `/api/img/*`, `tests/test_chartimg.py` | needs `plots` pack; the font cache dir is set under the packs/state folder; image sizes capped | M |
| OB-4.4 | **Routines + recipes**: `.pbb` files with `$VAR`, `$ARGV[n]`, B3-calendar date keywords, `foreach`, REC/STOP; recipes as shareable JSON (workspace + params) | `routines.py`, `command.ts`, `functions/launchpad.ts` | grammar written fresh (OpenBB's drops lines with `#`) | S–M |
| OB-4.5 | Link channels carrying date range / country / series id (not only ticker) | `panels.ts`, `state.ts` | | M |
| OB-4.6 | Connector contract test helper (per-stage: request → raw → typed) + recorded fixtures; error taxonomy (204/422/502); partial-failure fan-out; uniform provenance envelope | `net.py`, `connectors.py`, tests | adopt per new connector first, retrofit later | S–M |

### 5.1 The MCP server (OB-4.3), design

What it is: a **local stdio MCP server** so Claude Desktop, Claude Code or any MCP client can query the terminal's data.
It never listens on a network port. Built from the OpenBB MCP server's good ideas and without its gaps (the notes found no
tool-call limits, no result truncation, no `readOnlyHint`, and an `install_skill` tool that lets a client write to disk).

- **Process:** `python scripts/pbb_mcp.py` (installed: the bundled Python) speaks JSON-RPC 2.0 over stdin/stdout (initialize,
  `tools/list`, `tools/call`, `prompts/*`, `resources/*`) — implementable with the stdlib. It is a thin client of the
  worker's HTTP API on `127.0.0.1:18100` with the OB-4.0 token. **The PersonalBB app (worker) must be running**; otherwise the
  tools return one clear error ("open PersonalBB"). Tests and dev point it at a test worker with `PERSONALBB_WORKER_URL`.
- **Tools (read-only, every tool annotated `readOnlyHint: true`):**
  - discovery: `list_categories`, `search_functions` (keyword search over the OB-4.2 catalogue), `describe_function`;
  - one generic `get_data(route, params)` restricted to routes flagged `expose: mcp` by OB-4.1;
  - ~15–20 pinned tools for the most useful screens (quote/history, financials, ratios, macro series, curves, Focus, COT,
    news search, filings list, screen, risk/vol stats, calendar); pinned tools are generated from the catalogue, not
    hand-written;
  - `render_chart` (OB-4.7, needs `plots`): returns a PNG image content block for a price/series/curve request.
- **Result shaping for the model:** compact records with **units, as-of date and source on every result** (OpenBB's `to_llm`
  is a bare JSON dump), long lists trimmed to head/tail with a count (the `ai._shrink` logic is reused), a hard
  response-size cap, numeric precision limited, and a `provenance` block that matches the ASK source chips.
- **Prompts and resources:** the Workflows (and later saved workflows, OB-5.4) are exposed as MCP prompts; the function
  catalogue and `FLDS` are exposed as resources.
- **Safety:** default-deny exposure (OB-4.1); **ledger, portfolio analytics, alerts, accounts, keys, FactSet data and the
  Jupyter URL are never exposed** (FactSet data must never leave the app: licence rule in `BACKLOG.md`); an opt-in switch
  in Settings can later allow portfolio tools; every tool result is marked as untrusted data (news and filings can carry
  injected instructions); per-minute and per-day call caps so a runaway client cannot burn provider quotas (brapi has a
  monthly quota); a local call log (tool, route, status, duration; no payloads) visible in `STATUS`; no write tools, no
  file access, no code execution.
- **Client setup:** a **Settings → MCP** panel shows a ready-to-copy snippet for the client's config file (and the exact
  command). The app does **not** edit Claude Desktop's or any other tool's configuration on its own.
- **Tests:** JSON-RPC conformance (initialize/list/call with recorded transcripts), exposure test (every non-exposed route
  is refused and absent from `tools/list`), size-cap and rate-limit tests, injection-marking test, worker-down test.
- **Order:** OB-4.0 (token) → OB-4.1 (exposure) → OB-4.2 (catalogue) → OB-4.3 (server) → OB-4.7 (images, optional).

## 6. Phase 5: ASK upgrades (from `agents-for-openbb` / `openbb-ai`)

| id | Item | Design | Files | Effort |
|---|---|---|---|---|
| OB-5.1 | **Follow-up chips** | after the answer the model calls `suggest_followups` (2–3 short questions) or ends with a fenced block; UI renders chips that send the text | `ai.py` (tool + event), `ai.ts` | S |
| OB-5.2 | **Feedback** (thumbs, tag list, comment) | stored with the turn in the conversation store (local only, never sent); a "downvoted" filter in History; export to a regression file | `ai.py`, `ai.ts`, `tests/test_ai.py` | S–M |
| OB-5.3 | **`show_chart` tool** | input: `type` (line, bar, scatter, pie), `data` ≤ 2,000 rows, `x_key`, `y_keys`, `title`; validated server-side (keys exist, numeric, no HTML); event `chart` in the NDJSON stream; persisted in the transcript; drawn with the terminal's own chart helpers; "open as panel" button when the data came from a known route; **no raw HTML from the model** | `ai.py`, `ai.ts`, `charts.ts` helpers, `tests/test_ai_chart.py` | M |
| OB-5.4 | **Save thread as workflow** (`save_skill` idea) and a lightweight workflow catalogue loaded on demand | model distils the thread into a script (title, steps, commands); stored locally and in encrypted settings sync; shown in the Workflows menu | `ai.py`, `ai.ts`, `settingsync.py` | S–M |
| OB-5.5 | **Screen awareness**: open panels (command, tickers, params) sent as secondary context; `read_panel` re-runs the panel's route; respects `allow_portfolio` | the UI sends the panel list with each ask; the tool is a thin wrapper over `api_get` | `ai.py`, `ai.ts`, `panels.ts` | M |
| OB-5.6 | **External MCP tools in ASK** | user-configured servers, allow-listed tools, each call shown in the thread, results treated as untrusted data; consent per server | `ai.py`, `settingsdialog.ts` | M |
| OB-5.7 | **PDF quote highlight** in the DOCS viewer | needs word coordinates: pdf.js in the UI, or `pdfplumber`/`pypdf` in an optional pack | `docview.ts`, `aidocs.py`, `pdftext.py` | M–L |

## 7. Phase 6: operations (from OpenBB desktop/CI)
Tray + background data refresh (README roadmap), signed updater feed, cloud code signing, SBOM, a log ring buffer with a log
window. Not detailed here; start after Phases 0–2.

## 8. Order and parallel tracks

1. **OB-0.1 spike first** (decides D1–D2 with real numbers). In parallel, because they need no packs: **OB-2.1**, **OB-4.1**,
   **OB-5.1/5.2**, and the Phase 1 items.
2. Tracks with **disjoint files** that sessions or sub-agents can run at once:
   - **T-deps:** OB-0.2 → 0.7.
   - **T-data:** OB-1.x, OB-2.2–2.3 (new source modules; each only adds a line to `ROUTE_MODULES`/`index.ts`).
   - **T-charts:** OB-3.1 → 3.2 → 3.3 (TypeScript first, then the Python port).
   - **T-ask:** OB-5.1 → 5.2 → 5.3 → 5.4 → 5.5.
   - **T-arch:** OB-4.0 and 4.1 first (both small), then 4.2 → 4.3 (MCP), then 4.4; OB-4.7 after the packs exist.
3. Pack-dependent items (OB-3.4, 3.5, 3.7, 4.7) wait for OB-0.3; OB-0.4 (wheelhouse) decides the installer size.
4. Review checkpoint after each phase: tests green, README counts, BACKLOG updated, no change in behaviour of existing functions.

## 9. Risks
- **Installer size and first-run time** (§1.3 item 11): mitigated by packs and a size budget.
- **Binary wheels under the embedded Python** (DLL search paths, AV false positives): the spike decides.
- **Upstream fragility** (USDA, FINRA TRACE, Cboe CDN): cache + canary; label delayed or unofficial data.
- **Prompt injection** through news, filings, MCP results, chart/HTML artifacts: structured data only, allow-list, no raw HTML.
- **Behaviour drift** when retrofitting units/provenance: golden-value tests, per-source flags.
- **Licences/terms:** personal-use data terms (Cboe, Yahoo); AGPL does not apply here (OpenBB is Apache-2.0), but notices are required for any copied code.

## 10. Decisions (answered 2026-11-09)

| # | Question | Answer | Effect on the plan |
|---|---|---|---|
| D1 | Bundle the wheelhouse in the installer or download on demand? | **Bundle** | §1.3 items 2 and 11; installer ≈ 115–120 MB (estimate), 150 MB is the alarm threshold |
| D2 | Include scipy and statsmodels? | **Yes** | `analysis` pack has them; Johansen, GLS/panel regression, Shapiro–Wilk are in scope (OB-3.4, 3.5, 3.7) |
| D3 | Compute indicators in the worker as well? | **Yes** | OB-3.3: `indicators.py` plus shared golden-vector tests with the TypeScript versions |
| D4 | Which library was "pymathlib"? | **matplotlib**, "if useful" | Useful server-side only → optional `plots` pack, OB-4.7 (§1.1) |
| D5 | Build the MCP bridge? | **Yes** | OB-4.3 expanded in §5.1; new prerequisite OB-4.0 (UI↔worker token); chart images via OB-4.7 |

Still open (small): the final mnemonics for new functions (collision check at implementation time); whether the installer
should offer the packs at the first-run assistant or only on first use (default in this plan: on first use, with a
"install analysis packs now" button in `SOURCES → Packs`).
