# OpenBB ODP: integration surfaces and UX, and what PersonalBB can borrow

Slice: platform_api (Workspace backend), MCP server, desktop app, CLI, examples/assets, packaging and CI.
Source read (read-only, nothing executed or imported): `C:\Users\hypir\Desktop\TerminalSources\OpenBB-ODP`.
PersonalBB context: only `repo\README.md` and `repo\docs\analise-e-roadmap-2026-11.md`. I did not read PersonalBB code,
so every "PersonalBB today" statement below comes from those two docs; anything else is marked as assumption.

Evidence notes (what I looked for and did NOT find in ODP, so nobody wastes time on it):
- No `papermill`, no "/reports" command, no report templating in the CLI. `grep -ri papermill` over the repo: zero hits.
  (The old OpenBB Terminal had them; ODP does not.) Only `examples/*.ipynb` notebooks exist.
- No PyInstaller/`exe` packaging. `pyinstaller` appears only in `.codespell.skip`. Python distribution for the desktop
  app is a per-user Miniforge/conda env, and for the CLI it is plain `pip install openbb-cli`.
- No Excel add-in code. Excel appears only as (a) a consumer claimed in the root README ("Workspace and Excel for
  analysts") with no code in this repo, and (b) `.xlsx` export in the CLI (`save_to_excel`, `--sheet-name`,
  overwrite/append modes). So there is nothing to learn about Excel add-ins here.
- MCP server: no tool-call limits, no response truncation, no `readOnlyHint`/annotations (grep for
  `readOnlyHint|annotations|destructiveHint` returns nothing relevant). `to_llm` exists only as
  `OBBject.to_llm()` in core (`openbb_core/app/model/obbject.py:332`): JSON records, ISO dates, nothing else.
  The MCP server always returns the full OBBject (confirmed in `skills/work_with_server/SKILL.md`, "LLM Mode").
- `refetchInterval` / `wsEndpoint` / `imgUrl` exist in the widget vocabulary but there is no documentation in this
  repo of the Workspace front-end behaviour (Workspace itself is closed source). Everything about how the client uses
  a field is inferred from field names and examples; I flag those inferences.

Method note (honesty): I parsed a few JSON data files (mock_widgets.json, apps.json, sec widgets.json) with Python's
`json` module to count keys. My first such run started from a working directory inside the source tree without `-I`;
I then checked that no `json.py`/`collections.py` shadow file exists there. Later runs used `python -I` from `/tmp`.
No ODP code was imported or executed.

---

## 1. Workspace backend contract (platform_api)

Files: `openbb_platform/extensions/platform_api/openbb_platform_api/{app/app.py, utils/widgets.py, utils/openapi.py,
utils/merge_widgets.py, service/*.py, models/response.py, models/query.py, assets/default_apps.json}`;
real examples in `providers/bls/openbb_bls/assets/apps.json`, `providers/sec/openbb_sec/assets/widgets.json`,
`providers/tmx/openbb_tmx/routers/{equity,udf}.py`; tests fixtures `tests/utils/mock_widgets.json`.

### 1.1 What `openbb-api` serves
A normal FastAPI app plus four reserved routes registered in `app/app.py` (only if the host app has not mounted its own):
- `/` landing page HTML.
- `/widgets.json`: dict `widgetId -> widget` (not a list). Built from the OpenAPI document at startup
  (`app.openapi()` then `build_json`). Ephemeral by default (rebuilt each run); `--editable` writes it to disk and on
  rebuild shows a DeepDiff and asks overwrite / append-only-new / ignore (`service/widgets_service.py`).
- `/apps.json`: list of app templates (see 1.5).
- `/agents.json`: Copilot agent registry (only with `--agents-json` or router-attached `*agents.json`).
- Every response carries header `X-Backend-Type: OpenBB Platform`.
- Any route whose path ends in `widgets.json`, `apps.json` or `agents.json` (other than the root one) is called at
  startup and merged, with relative `endpoint`/`wsEndpoint`/`imgUrl`/`params[].endpoint`/`optionsEndpoint` rewritten
  to absolute under the router prefix (`utils/merge_widgets.py`). That is how a provider package ships its own
  hand-written widgets/apps (sec ships `assets/widgets.json`, bls ships `assets/apps.json`).
- CORS: `allow_origins=["*"]` by default (`openbb_core/app/model/api_settings.py`), applied by
  `apply_cors_from_system_service`. Needed because Workspace is a web app (pro.openbb.co) calling a local backend.
  Do not copy this default (PersonalBB's Host/Origin guard is better).
- Other launcher knobs: `--exclude '["/api/v1/*"]'`, `~/.openbb_platform/widget_settings.json` `{exclude:[...]}`,
  `--no-build`, `--widgets-json`, `--apps-json` (default `~/OpenBBUserData/workspace_apps.json`, created empty so the
  user can drop apps exported from Workspace into it), `[middleware] hooks=["pkg.mod:async_fn"]` (validated at startup:
  must be `async def (request, call_next)`; misconfig fails fast), `--spec cli.spec` proxy mode (every spec command
  becomes a route that forwards to `base_url`; `[spec.headers]` overrides client headers so a client cannot smuggle its
  own auth upstream).

### 1.2 How a REST route becomes a widget (`utils/widgets.py::build_json`)
Per (route, provider) pair, one widget:
- `widgetId = "<route path, prefix stripped, '/'->'_'>_<provider>_obb"`, e.g. `economy_survey_sloos_fred_obb`.
  Routes without a `provider` enum use provider `custom`. Different providers get different param lists and columns
  (provider-specific params are filtered by `available_providers`).
- `name`, `category`, `subCategory` derived from path segments (`/economy/survey/sloos` -> category Economy,
  subCategory Survey, name "SLOOS"); a `TO_CAPS_STRINGS` list (about 50 acronyms: PCE, CPI, GDP, EPS, EBITDA, ISIN...)
  fixes title-casing. `description` = route description. `source` = `[provider display name]`.
- `endpoint` = route path; `runButton` false (true only for SSRM tables); `gridData {w:40,h:15}` default
  (metric defaults to 4x5, pdf to 20x25; the grid appears to be 40 columns wide because `w:40` is full width and
  default_apps layouts use x,w up to 40: inferred).
- `mcp_tool: {mcp_server: "Open Data Platform", tool_id: "<widget_id_without_provider>"}` links the widget to the MCP tool
  of the same route (spec-driven proxies namespace it `<spec_stem>__<id>`). So widget metadata and tool metadata are
  one record family.
- `data: {dataKey, table: {showAll: true, enableAdvanced: true, columnsDefs: [...]}}`.
  `dataKey` is `"results"` when the 200 response is an `OBBject` (the envelope), else `""`. Type `markdown` if the
  response schema is a bare `string`, else `table`. A `chart` query parameter on the route spawns a SECOND widget
  `<id>_chart` with `type: chart`, a hidden boolean param `chart=true`, `defaultViz: chart` and
  `dataKey: "chart.content"` (a Plotly figure inside the OBBject).
- POST routes are NOT widgets unless they are SSRM (`AgGridRowsRequest`/`AgGridRowsResponse` in the signature,
  auto-detected by walking the pydantic `allOf` chain; widget type `ssrm_table`, `dataKey ""`, `runButton true`),
  `omni` (`OmniWidgetInput`, POST with a text `prompt`), or `multi_file_viewer`. `text/event-stream` routes are skipped.
- Form widgets: a GET with `widget_config.form_endpoint=/post_path` plus a POST taking one pydantic model becomes one
  widget with a `type: form` param (`endpoint`, `inputParams[]`, auto-added `submit` button). Submitting POSTs, a 200
  refreshes the GET widget.

### 1.3 Widget types seen in code/examples
`table` (ag-grid), `markdown`, `chart` (Plotly JSON), `metric` (`MetricResponseModel {label,value,delta}`),
`pdf` (`PdfResponseModel`, base64 or url, `data_format {data_type: pdf}`), `omni` (prompt box; response `content`
auto-parsed to table/chart/text via `data_format.parse_as`), `ssrm_table`, `multi_file_viewer`
(param `roles: ["fileSelector"]`), `newsfeed`, `iframe` (endpoint may be an external URL), `html`
(auto for `text/html` responses from the Flask introspector in core), `advanced_charting`, `form`.
Widget-level extras: `refetchInterval` (seen `false`, or ms; semantic inferred: auto-refresh period, false = off;
sec provider sets false on slow/heavy widgets), `defaultViz`, `searchCategory`, `wsEndpoint` (only handled in the merge
helper/test: a WebSocket stream endpoint), `imgUrl`.

### 1.4 Parameter model (`params[]`)
Fields: `paramName`, `label`, `description`, `optional`, `type` (`text|number|date|boolean|endpoint|form|tabs|button`),
`value` (default), `show` (false hides it: used for `provider` and `chart`), `options [{label,value}]`,
`multiSelect`/`multiple`, `style {popupWidth}`, and for dynamic dropdowns
`type:"endpoint", optionsEndpoint:"/api/v1/...", optionsParams:{"symbol":"$symbol"}` (dependent options: the
`$name` placeholder is substituted with the current value of another param: seen in sec `calendar_year` depending on
`symbol`, bls documents depending on `category`/dates).
Type inference from the OpenAPI schema: string->text, number->number, `*_date` or `date`->date, `timeframe`->text,
`limit`->number, bool->boolean, arrays->text with "Multiple comma separated items allowed" and `multiSelect`.
`Literal[...]`/enum/`choices` become `options` (per-provider). Authors override via `Field(json_schema_extra=
{"x-widget_config": {...}})` on a param or column, or `openapi_extra={"widget_config": {...}}` on the route.
Overrides are DEEP-MERGED by key: arrays of dicts match on `paramName` (params) or `field` (columns), so you patch one
column without restating the rest (`deep_merge_configs`). Keys prefixed `$.` in a model-level `x-widget_config` are
hoisted to the widget level (how `MetricResponseModel` sets `type: metric`, `PdfResponseModel` sets
`type: pdf, refetchInterval: false, category: File`). `exclude: true` removes a route/param/column.

### 1.5 Table columns (`columnsDefs`) and cell renderers
Generated from the pydantic response schema (`data_schema_to_columns_defs`):
- `field` (snake_case), `headerName` (title with acronym fix), `headerTooltip` (field description),
  `cellDataType` (`number|text|date|dateString|boolean`: date-time -> `date`, plain date -> `dateString` so
  "2024-03-31" is not timezone-shifted), `formatterFn` (`none|int|percent|normalizedPercent`), `renderFn`.
- Heuristics: `date`/`symbol` columns pinned left; a `date` column sorts desc by default; integers get `int`;
  identifier columns (cik, isin, figi, cusip, sedol, symbol, element_id...) forced to text with no number format;
  year columns forced to text to avoid "2,023"; options Greeks `formatterFn none`, delta/theta/rho `greenRed`;
  `change` column `greenRed`; option `chains` hide helper columns.
- Unit semantics live in the DATA MODEL: `json_schema_extra={"x-unit_measurement": "percent",
  "x-frontend_multiply": 100}` => `formatterFn: normalizedPercent` (value is a fraction, multiply by 100) vs `percent`
  (already in points), plus `renderFn: greenRed`. Currency units: `x-unit_measurement: "currency"`; per-column
  `prefix:"$"`, `suffix:"B"` (money measures).
- Renderers vocabulary seen across providers: `greenRed` (46 uses), `cellOnClick` with
  `renderFnParams {actionType:"groupBy", groupByParamName:"code"}` (40: clicking a cell pushes its value into a
  group/param: this is drill-down linking), `hoverCard` (29), `columnColor` (18).
- Chart toggle for tables: columns carry `chartDataType` = `time | series | category | excluded`
  (361 `excluded`, 81 `series`, 50 `category`, 27 `time`), plus `hide`. So any table can switch to a chart view and
  the column roles tell the client which column is the x-axis and which are series. bls adds helper widgets "table-first,
  with a chart toggle" (`charts_common.py`).

### 1.6 Ticker/symbol linking and `apps.json`
Widget side: a param is linkable simply by name; `symbol` params with
`{"type":"endpoint","optionsEndpoint":".../symbol_choices","style":{"popupWidth":850}}` give a searchable picker
(nasdaq `SYMBOL_CHOICES_ENDPOINT`, 299 `type: endpoint` uses in the repo).
App side (the only place linking is declared; verified in `providers/bls/.../apps.json`):
```
app = { name, img, img_dark, img_light, description, authentication (free text: "get your key at..."),
        allowCustomization,
        tabs: { <id>: { id, name, layout: [ { i: <widgetId>, x, y, w, h,
                                              groups: ["BLS Symbol", ...],        # group NAMES this widget follows
                                              state: { params: {...},            # saved param values
                                                       paramOrder, chartView {enabled, chartType},
                                                       chartModel, columnState {default: {columnPinning,
                                                         columnVisibility{hiddenColIds}, columnOrder, sort, focusedCell,
                                                         scroll}} } } ] } },
        groups: [ { name, type: "param" | "endpointParam", paramName, defaultValue } ] }
```
- A group = (name, paramName, defaultValue). Widgets list the group names they subscribe to; changing the value in
  one widget propagates to every widget in that group that has a param named `paramName`. `endpointParam` = the param
  whose options come from an `optionsEndpoint` (symbols/series ids); `param` = a plain param (e.g. `category`).
  A widget can be in several groups (e.g. `["BLS Survey Category", "Group 3"]`). Group `defaultValue` may be a list
  (multi-select symbol). The `param`/`endpointParam` meaning is inferred from names/data, not documented here.
- So OpenBB links on ANY param name (symbol, category, country, series id), not only a "ticker", and groups are named
  and carry defaults. PersonalBB's A-F colours are the same idea restricted to one channel (the security).
- Server-side validation worth stealing (`app/app.py::get_apps_json`): an app is served only if every widget id in its
  layout exists in the current `widgets.json` (`rich_note*` ids exempt). Apps that reference a widget the backend
  does not have are silently dropped, never half-rendered.
- Layout = free grid, `x/y/w/h` integers; `default_apps.json` ("Example FRED App") has tabs "Search", "Release Tables",
  "Bond Indices"...; each tab is one screen of widgets with pre-filled params (`query: "pce"`, `symbol: "RPI,PCE"`,
  `transform: pc1`, `start_date`), pinned columns, sort models. Exports from Workspace even capture scroll offsets and
  focused cell (a UI-state snapshot, not a minimal recipe).

### 1.7 OHLC/price data mapping
There is NO automatic OHLC-to-widget mapping in platform_api. Two paths:
1. Generic: `equity/price/historical` is a table widget (`date` pinned, `open/high/low/close/volume` number columns),
   and with the `chart` param a Plotly widget (`dataKey chart.content`) rendered by `openbb_charting`
   (candlesticks etc. server-side as Plotly JSON). In MCP, candlestick/ohlc figures become a `table` artifact (rows
   `{series, trace_type, x, open, high, low, close}`), only line/bar/scatter/pie/donut become `chart` artifacts
   (`mcp_server/app/artifacts.py`).
2. Native charting: widget `type: "advanced_charting"` with `endpoint: "api/v1/tmx/udf"` and
   `data: {defaultSymbol: "AC", updateFrequency: 60000}`; the backend implements the TradingView UDF protocol
   (`/config`, `/search`, `/symbols`, `/history`, `/time`), where `/history` returns columnar arrays
   `{s:"ok", t:[unix], o:[], h:[], l:[], c:[], v:[]}` (or `{s:"no_data"}` / `{s:"error",errmsg}`) and `/config` lists
   `supported_resolutions`, `supports_search`, `exchanges`, `symbols_types`. That is the only candles contract in the repo.

### 1.8 What this says about a "widget metadata" model for PersonalBB functions
PersonalBB: 125 functions/mnemonics in `apps/desktop/src/functions/*.ts`, worker routes registered by module
(206 routes per the roadmap doc), panels in colour groups A-F that follow one security, saved workspaces, panel pop-out.
OpenBB's lesson is that ONE metadata record per function should serve the UI panel, the Ctrl+K entry, `HELP`, `APIDOC`,
ASK tool definitions, an MCP tool, and a test. Proposed shape (my synthesis, not OpenBB's schema):
```
FunctionMeta {
  id: "FIN", mnemonic, title, category, subCategory, description, source: ["CVM","SEC"],
  params: [ { name:"security", label, type:"security|enum|number|date|boolean|text|series|country",
              link: "security",                  # channel it can be linked on (generalises the A-F ticker link)
              default, optional, show,
              options | optionsEndpoint+optionsParams{"security":"$security"},   # dependent dropdowns
              multi: true } ],
  data: { endpoint:"/api/fin/{security}", key:"results", output:"table|chart|markdown|metric|pdf|news|html",
          refetchInterval: false|ms },
  columns: [ { field, header, tooltip, type:"number|text|date", unit:"percent_fraction|percent_points|bps|currency:BRL|int|none",
               format, render:"greenRed|link|hover", pinned, hide, chart:"time|series|category|excluded" } ],
  panel: { defaultSize:{w,h}, minSize },
  expose: { ask: true, mcp: true, category: "fundamentals", private: false },   # access policy
  prompts: [ { name, content:"Analyse {security}...", args:[...] } ]
}
```
Two pieces matter most: (a) the `unit` field (OpenBB's `x-unit_measurement` + `x-frontend_multiply` exists exactly
because "0.05 vs 5" is an endemic bug; it helps ASK too), and (b) generalising the link channel from "security" to a
named, typed channel with a default (OpenBB groups), so one group can also carry a date range, a country or a series id
(useful for `SERIES`, `CALC`, `ECON`, `CAL`, `FOCUS`, which are not ticker-centric).
Recipes (roadmap doc section 3: "Analisar empresa" = DESC+FIN+CHART+COMP+DOCS in one group, "Revisar carteira",
"Macro do dia") map 1:1 to OpenBB `apps.json`: `tabs -> layout -> {function id, x,y,w,h, groups, params}` + `groups`.

---

## 2. MCP server (`openbb_platform/extensions/mcp_server`, v2.0.1, built on FastMCP >= 4.0.9)

Files: `app/app.py` (create_mcp_server), `app/{discovery,pipeline,artifacts,auth,cli_tools,middleware,config,args}.py`,
`models/{settings,mcp_config,category_index,prompts,tools}.py`, `utils/{fastapi,choices}.py`, `skills/*/SKILL.md`, README.

### 2.1 How tools are produced
- `FastMCP.from_fastapi(app, route_maps=..., mcp_component_fn=customize_components)`: EVERY FastAPI route becomes a
  tool by default (catch-all route map `.*` -> `MCPType.TOOL`; a route can be `resource`/`resource_template` through
  `openapi_extra.mcp_config.mcp_type`). This is the opposite of curated design, and it works because OpenBB routes
  are already typed (pydantic) with docstrings.
- Tool name = path after the API prefix, skipping `{placeholders}`: `/equity/price/historical` ->
  `equity_price_historical`; non-GET methods on a multi-method path get a `_post` suffix; `mcp_config.name` overrides.
- Category = first path segment; subcategory = second segment when the path has 3+ segments, else `general`.
- Per-route `openapi_extra.mcp_config` (validated by `MCPConfigModel`; invalid config is logged and ignored):
  `expose` (false hides the route), `mcp_type`, `methods`, `exclude_args` (hide params, must have a default),
  `name`, `tags`, `enable`, `describe_responses`, `mime_type`, `prompts[]`.
- Token hygiene applied to each tool: input schema through `compress_schema`, every object-model description trimmed to
  its first paragraph (`_trim_model_descriptions`), tool description cut to the brief part before the
  "**Query Parameters:/Responses:**" sections unless `describe_responses` (default false), output schema rewritten so
  `chart` is an artifact schema.
- Parameter "valid values" (`utils/choices.py::expose_choices`): enums from provider `choices` and
  `x-widget_config.options` are put in the JSON schema (`enum`); per-provider differences are listed in the description
  ("Valid values for provider oecd (comma-separate several): ..."); a param whose values come from an options
  endpoint says: "Get the valid values from the `derivatives_options_strikes` tool with symbol=<the symbol you pass here>."
  This is the same `optionsEndpoint` metadata the Workspace uses, reused to guide the model.

### 2.2 Huge tool surface: categories, discovery, activation
- Default (discovery OFF): all tools from `default_tool_categories` (default `["all"]`) are listed. Others are disabled.
  `allowed_tool_categories` is a hard allowlist: other categories are never registered, searched or callable (also not
  through `run_pipeline`). `route enable: true/false` overrides per route.
- `--tool-discovery` (opt-in): list contains only `available_categories` (tree with counts), `available_tools(category,
  subcategory?)` (names + one-sentence descriptions from `CategoryIndex._first_sentence`), `search_tools(query)`
  (FastMCP `BM25SearchTransform`, `max_results=5`, returns full definitions with input schemas; implemented in
  `app/discovery.py`, 30 lines) and `call_tool(name, arguments)`. Hidden tools can also be called directly by name.
- Design choice worth noting: discovery is STATELESS. There is no "activate tool" session state (an earlier design
  would have needed it); every client sees the same list, safe for multi-user and stateless clients.
- Always-on extras: `list_prompts`/`get_prompt` (via `PromptsAsTools`), `list_resources`/`read_resource`
  (`ResourcesAsTools`), `install_skill`, `run_pipeline`; plus 4 CLI dispatcher tools when `openbb-cli` is installed.
- `list_page_size` setting paginates tools/resources/prompts lists.

### 2.2b `run_pipeline` (server-side chaining)
`steps:[{id, tool, arguments, inputs:{argName: earlierStepId}}], outputs:[ids]`. Validates before running (unique ids,
inputs must reference EARLIER steps, no recursion), feeds an earlier step's `results` (or artifact rows, or its lone
`result`, or whole output) into a later step's argument, returns only the selected outputs. Purpose: data-processing
tools (`technical_rsi`, quant, econometrics) take rows as a `data` argument; chaining on the server stops a 5-year
price history from passing through the conversation. Failure is reported as `Step 'x' (tool) failed: ...`.

### 2.3 Prompts, resources, skills, instructions
- System prompt file -> prompt `system_prompt` + resource `resource://system_prompt` + MCP `instructions`.
- Server prompts JSON: `{name, description, content with {placeholders}, arguments:[{name,type,default,description}],
  tags}`; arguments without default are required; invalid prompts logged and skipped.
- Inline route prompts in `mcp_config.prompts`: rendered as "Use the tool, <tool>, to perform the following task.\n\n...",
  and appended to the tool description as "**Associated Prompts:**" with argument names, so the model finds the recipe
  next to the tool.
- Skills (`skills/{develop_extension,build_workspace_app,configure_mcp_server,work_with_server,use_openbb_cli}/SKILL.md`)
  are exposed as `skill://<name>/SKILL.md` resources via FastMCP `SkillsDirectoryProvider`; vendor providers for
  claude/cursor/vscode/copilot/codex/gemini/goose/opencode. `work_with_server` is a 800-line operator manual for the
  agent (discovery steps, provider choice, "empty results is not an error", validation-error reading, never guess
  enum values). If skills exist and no system prompt file does, a default prompt tells the agent to `list_resources`.
- `install_skill` lets ANY connected client write files into the server's skills directory (path-traversal checked).
  README itself warns to keep the directories read-only or use `server_auth`. Do not replicate a write tool.

### 2.4 Transports, auth, middleware
- Transports: `streamable-http` (default, `http://127.0.0.1:8001/mcp`), `sse`, `stdio` (Claude Desktop example uses
  `uvx --from openbb-mcp-server --with openbb openbb-mcp --transport stdio`). Cursor/VS Code use the URL.
- Auth: `server_auth=(user,pass)` -> Bearer token = base64("user:pass") (`app/auth.py`, constant-time compare). That
  is Basic-auth in a Bearer wrapper, only safe on TLS/localhost; any FastMCP `AuthProvider` (e.g. JWTVerifier) can be passed
  programmatically. `client_auth` sends httpx auth to the wrapped API. `[mcp.auth] hooks` / `[mcp.middleware] hooks`
  are Starlette-style async hooks that wrap HTTP/SSE only (not stdio). Layered `openbb.toml` config with `[env]`
  `$VAR` substitution. CORS built from system settings (`expose_headers=["Mcp-Session-Id"]`).
- `--spec` proxy mode serves an `openbb-cli` `.spec` file as upstream (multi-spec via `[mcp.spec.NAME]`).

### 2.5 Response shaping for LLMs
- Full OBBject returned: `{id, results[], provider, warnings[], chart, extra{metadata{arguments,duration,route,timestamp},
  results_metadata}}`. No truncation, no row cap in the MCP layer. Token control is by tool design (discovery, brief
  descriptions, `run_pipeline`, artifacts) not by trimming results. `OBBject.to_llm()` (records JSON, ISO dates) and the
  Python `output_type: llm` are the only compact forms and are not used by MCP.
- `ChartArtifactMiddleware` replaces Plotly figures with Workspace artifacts: `{type: chart|table, name, description,
  uuid, content:[rows], chart_params:{chartType: line|bar|scatter|pie|donut, xKey, yKey[] | angleKey, calloutLabelKey}}`.
  Decodes Plotly typed arrays (`bdata` base64) in pure struct code. The agent is told "present the artifact as it is".
- Error semantics in the manual: 422 detail with `loc`/`msg`; 401/403 provider-credential problems; 429 rate limit;
  `results: null`/`[]` is NOT an error.
- CLI dispatcher tools (`openbb_dispatch`, `openbb_batch_dispatch`, `openbb_list_commands`, `openbb_describe_command`):
  result envelope `{id, ok, result, error:{type,message}}` that never raises, per-request errors in batches, concurrent
  batch, per-call `server_url` for remote targets.

### 2.6 What PersonalBB should take
See idea table (section 6): items 7 to 14. Key points specific to PersonalBB:
- Its worker is stdlib-only and its API is read-only GET for data, so an MCP server fits naturally. MCP stdio is
  newline-delimited JSON-RPC 2.0 (`initialize`, `tools/list`, `tools/call`, `prompts/*`, `resources/*`); writing it in
  stdlib is a few hundred lines. (This protocol detail is from my own knowledge, not from the OpenBB source.)
- The roadmap doc states ASK currently "reaches sensitive routes (user list, Jupyter URL with token)" and that the
  worker has no UI<->worker token. An MCP surface multiplies that exposure, so the allowlist and token come first.
- OpenBB's default is to list all tools. With 125 functions and about 200 routes that would be tens of thousands of
  tokens per session; use discovery by default plus about 15-20 pinned tools.

---

## 3. Desktop app (`desktop/`, Tauri 2 + React, v1.0.2)

### 3.1 Architecture
- Stack: Tauri 2.11 + Rust 2024 (rust-version 1.90) + React/TanStack Router/Tailwind (`@openbb/ui-pro`), README says
  ~50/50 Rust/TypeScript, ~35 MB installed (12 MB compressed). It is a tray app / control panel, NOT a research UI.
- Purpose: give a non-admin user a working ODP: installs Miniforge (conda) per user, creates a conda env `openbb`
  from a generated `environment.yaml` (python 3.10-3.14, nodejs, jupyterlab + LSP, `openbb-platform-api`,
  `openbb-mcp-server`), then supervises backends. Capabilities: environments, extensions, API keys, backends,
  Jupyter, logs, updater, uninstall, tray.
- Rust modules (`src-tauri/src`): `main.rs` (tray, updater, single-instance, close-to-tray), `tauri_handlers/{startup,
  environments,backends,jupyter,credentials,helpers}.rs` (about 70 `#[tauri::command]`s), `utils/{process_monitor,
  command_sanitizer,certs,autostart/{windows,macos,linux},app_termination}.rs`, `uninstall.rs`.
- Python env management: `startup.rs` fetches the Miniforge installer list from the GitHub API
  (`conda-forge/miniforge` releases), falls back to hard-coded `latest/download` URLs, downloads, checks only
  `size >= 10 MB` (comment says 30 MB; NO checksum/signature verification found: grep for sha256/checksum/digest
  in `startup.rs` returns nothing), runs the installer silently into a user directory, then `conda env create`.
  `environments.rs` (150 KB): create env (with Python version radio 3.10-3.14), create from requirements file, list
  conda envs, list/install/update/remove extensions (pip packages), `execute_in_environment` (11 UI call sites),
  update env, remove env. Extension catalog = `assets/extensions/{provider,router,obbject}.json` generated by
  `assets/scripts/generate_extension_data.py` from each package's pyproject; UI shows `reprName`, `description`,
  `credentials[]`, `website`, `instructions` (markdown) per provider (`AddExtensionSelector.tsx`).
- Backends = named shell commands run inside an env: `BackendService {id,name,command,environment,auto_start,
  env_file,env_vars,working_directory,host,port,url,pid,status,started_at,error}`. Defaults created on first run:
  "OpenBB API" `openbb-api --host 127.0.0.1 --port 6900` and "OpenBB MCP" `openbb-mcp --transport streamable-http
  --host 127.0.0.1 --port 8001` (auto_start false). Status machine running/stopped/starting/stopping/error; stdout
  is parsed with regexes (`Started server process [pid]`, URL pattern) to learn pid and URL; ANSI stripped; output
  stored in a per-process ring buffer (`LogBuffer` VecDeque, `max_size`) and pushed to a separate log window via a
  `process-output` event; start kills whatever listens on the port first (`taskkill /F /PID`, `kill`, `fuser`).
  Jupyter servers: start/stop/list/check + their own log window.
- Credentials: reads/writes `~/.openbb_platform/user_settings.json` (also `system_settings.json`, `mcp_settings.json`,
  `.env`, `.condarc`); UI lists keys with required flag, visibility toggle, copy, and imports `.env`/`.json` with a
  per-key checkbox confirmation step.
- Tray menu (`main.rs`): Open Window, Go to Workspace (opens https://pro.openbb.co in the system browser),
  Environments, API Keys, Backends, "Start at Login in Background" (check item; per-OS autostart implementations),
  Check for Updates, Uninstall, Quit. Close button hides the window (`CloseRequested` -> hide), single-instance plugin,
  window effects (mica), dark theme default.
- Update: `tauri-plugin-updater` with a minisign pubkey in `tauri.conf.json`, endpoint
  `.../releases/download/ODP/latest.json`, custom `User-Agent: ODP-Updater` + `x-app-id` header (persisted random
  app id: anonymous install counting), Windows `installMode: passive`, after install a flag file
  `~/.openbb_platform/.show_on_restart` makes the app show its window after restart. A background check runs on start.
- HTTPS for local backends: `generate_self_signed_cert` (openssl crate) can add the cert to the user trust store
  (`certutil -user -addstore Root`, no elevation). Needed because Workspace is an HTTPS web page.
- Safety layers: `command_sanitizer.rs` (32 KB) is a regex deny-list (rm, sudo, curl|sh, iex, reg add...) over backend
  commands. It is shallow by nature (regex deny-lists are bypassable); capabilities are wide open (`fs:*` on `**`,
  `shell:allow-execute/spawn`, CSP `null`).
- Testing: Rust traits `FileSystem`/`EnvSystem` with `mockall` to unit test the handlers; vitest + Tauri mock for UI
  (`src/tests/**`), plus `test-unit-desktop-{win64,winARM,osx64,osxARM}` workflows.
- Uninstall flow in Rust (`uninstall.rs`, 30 KB) removes envs and files.

### 3.2 vs PersonalBB's shell (from README/roadmap)
PersonalBB: Tauri shell supervises ONE local worker (health probe, respawn with backoff, Job Object, replaces stale/dev
workers, sign-in gate in installed builds); installer is NSIS per-user with an embedded Python 3.13 embeddable package
verified by SHA-256; port fixed 18100; no auto-update, no signing, no tray/background mode, log without rotation
(roadmap items). Notable differences:
- ODP manages a heavyweight user-visible Python env (conda); PersonalBB's embedded, hash-verified Python is simpler
  and more deterministic. Keep it.
- ODP has things PersonalBB lists as pending: tray + close-to-tray + autostart, updater with signed manifest on GitHub
  Releases, log ring buffer + log window, code signing in CI, SBOM.
- Things NOT to copy: killing by port, regex command sanitiser, null CSP and wide fs/shell capabilities, trusting a
  download by size only, installing a root cert, `allow_origins=*`.

---

## 4. CLI (`cli/openbb_cli`, `openbb-cli`)

### 4.1 Shape
- Three modes (README): non-TTY one-shot (`openbb economy.gdp --provider oecd --limit 5` prints one JSON line,
  exit code 0/1/2), `--batch` NDJSON stdin/stdout with concurrent dispatch (`--batch-concurrency`), and `-i` REPL with
  prompt_toolkit completion and menu navigation (`equity` enters a menu, `..` goes up, `home`).
- Pluggable backends through a `Dispatcher` protocol (`dispatch(Request)->Response`): in-process `obb`, HTTP to an
  `openbb-api` server, `.spec` file, or ANY OpenAPI 3.x server (Congress.gov, NY Fed, USDA...). `.spec` (SPEC_VERSION 5)
  is a precomputed command/param/response schema: ~50 ms cold start vs ~2 s `import openbb`.
  Introspection: `--list-commands`, `--describe cmd[:provider]` (params and output schema per provider),
  reserved batch commands `__commands__`, `__schema__`. Multi-spec namespaces `--spec congress=congress.spec`
  with namespace-scoped headers/query (`-Q congress:api_key=...`); auth hooks (`module:attr`) can ALLOW/DENY and
  inject headers; denials also hide commands from `--list-commands` and `--describe`.
- Config cascade (low to high): defaults, `[tool.openbb-cli]` in pyproject, `~/.openbb_platform/openbb.toml`,
  `./openbb.toml` (walking up), `--config`, `.env` files, `OPENBB_*` env, flags. `--print-config-template`,
  `--show-config` (what is active across layers).
- `--generate-extension`: from a spec, writes a full installable OpenBB extension project (Provider, Fetcher per
  command, router per namespace, tests; credential-looking params auto-promoted to provider credentials).
- Argument parsing: `argparse_translator/` builds an argparse parser FROM THE FUNCTION SIGNATURE (single source of
  truth), narrows flags per provider (`--provider X` rejects other providers' flags at parse time), strips
  "(provider: ...)" annotations from help, boolean `--flag/--no-flag`.
- Autocompletion: custom `NestedCompleter` over prompt_toolkit built from the parsers (flags, choices, routine file
  names from `<export_dir>/routines`, `results --index` values/keys). Help: per-command `-h`, menu text with truncated
  descriptions.
- Output: modes `rich|json|tsv|html` (`outputs/`), exports `csv|json|xlsx|png|jpg|db|sqlite|sqlite3` with `--sheet-name`
  and an overwrite/append choice for xlsx. `results` command = registry of past OBBjects as a stack (`-i`/`-k`,
  `--chart`, `--export`); `load --file --register_key` puts a file into the registry.

### 4.2 Routines (`.openbb`)
- Run with `exe --file name.openbb [-i GME,AMC]`, `exe --example`, or `openbb file.openbb -i ...` / `-t` test mode.
- Syntax (`controllers/script_parser.py`, `routine_example.openbb`): one command per line, contextual navigation
  (`equity`, `profile --symbol aapl`, `../price`); `#` comments; `$VAR=a,b,c`; `$ARGV[0]`/`$ARGV[1:3]`;
  date keywords `$1DAYSAGO`, `$3MONTHSAGO`, `$2YEARSFROMNOW`, `$LASTFRIDAY`, `$NEXTMARCH`; loops
  `foreach $$X in A,B ... end`; first line `export <dir>` sets the export folder. The parser flattens everything to a
  `/`-joined command path and queues it into the REPL.
- `record --name --description --tag1..3` starts recording typed commands; `stop` writes
  `Title/Tags/Description` header comments + commands to `<export_dir>/routines/<name>.openbb` (refuses fewer
  than 5 commands). Tags come from a fixed `SCRIPT_TAGS` list (stocks, crypto, macro, report, screener...).
  `DEFAULT_ROUTINES_URL` (constants.py) points to a CMS "Routines" collection; grep finds no other use in `cli/openbb_cli`, so it is a leftover constant here.
- Known footguns: the parser drops ANY line containing `#` (even inside an argument/URL); variables are regex-based and
  error messages are Rich-markup strings; `run_scripts` and `exe` implement two slightly different variable systems
  (`$ARGV[i]` and `${key=default}` vs `$VAR`). Do not copy the grammar as is.
- No reports/notebook templating in ODP (see evidence notes). Reports are `examples/*.ipynb` (finance notebooks such as
  `copperToGoldRatio`, `impliedEarningsMove`, `openbbPlatformAsLLMTools`, `openbb_vs_langchain`) listed in
  `examples/content.json` with title/url/img/description for a gallery, plus a `streamlit/news.py` app and an
  `openbb-apachebeam` example.

### 4.3 vs PersonalBB's command line
PersonalBB already has mnemonics (`PETR4 FIN`, `AAPL US CHART 5MIN`), Ctrl+K search with an ASK tab, `LAYOUT`, `:theme`,
`HELP <FN>`, `LAST`, workspaces, CSV/TSV export, `QL`, `NB` notebooks, `SNAP`, `XL`, `APIDOC`. The missing pieces that
ODP shows a workable design for: replayable routines with parameters, a headless scripting mode (JSON one-shot and NDJSON
batch) usable from cron/agents, a command results stack, and introspection (`--describe`) from the same metadata that
drives completion.

---

## 5. Packaging, distribution, testing, CI

- Monorepo of ~30 independently versioned PyPI packages (core, each provider, each extension, cli, mcp-server, platform-api),
  each with `publish-openbb-<pkg>.yml` and `test-unit-<pkg>.yml` triggered by `paths:` filters (e.g. the mcp-server
  test runs on changes to `mcp_server/**`, `core/**`, `cli/**`), `concurrency: cancel-in-progress`,
  `permissions: contents: read`. Release flow: branches `feature|hotfix|release/*` enforced by a workflow, draft-release
  and changelog scripts.
- Quality gates in pre-commit: ruff format+check, `ty` type check per package, codespell, markdownlint, nbstripout
  (notebooks without outputs), detect-secrets with baseline, `detect-private-key`, a hook that refuses committed
  generated files (`openbb_platform/core/openbb/package/*`).
- Tests: pytest markers (`integration`, `requires_pandas`, `requires_extensions`, `linux`); provider tests use recorded HTTP
  cassettes (`pytest_recorder --record http`); every Fetcher has a `.test()` self-test; `integration/` folders hit live
  APIs (e.g. TMX UDF endpoints); platform_api tests use golden fixtures `mock_openapi.json` (200 KB) and
  `mock_widgets.json` (155 KB) to pin widget generation; mcp tests include `test_route_exposure.py` and a fixture router;
  cli has 54 test modules (about 2.2 MB of tests/tests-adjacent files in `cli/`, dwarfing the product code).
- Desktop CI (`build-desktop-win64.yml` etc.): vcpkg OpenSSL, copy OpenSSL DLLs, `cyclonedx-npm` + `cargo cyclonedx`
  SBOMs bundled as resources, `tauri build --no-bundle`, SIGN the exe/dlls with SSL.com eSigner
  (`sslcom/esigner-codesign@<pinned sha>` + CodeSignTool, secrets: username/password/credential id/TOTP secret), bundle NSIS
  (`installMode: currentUser`, webview bootstrapper), sign the installer, produce Tauri updater signature
  (`TAURI_SIGNING_PRIVATE_KEY`), publish to a GitHub release tag `ODP` with `latest.json`. Third-party actions pinned by
  commit SHA with a version comment.
- Distribution of the platform itself: `pip install openbb` (or `uvx --from openbb-mcp-server --with openbb openbb-mcp`),
  Docker/Dev Containers, Colab badge; the desktop app is the "no-terminal" route.
- Scaffolding: `cookiecutter/openbb_cookiecutter` generates an extension (provider, router, obbject, views) with tests.

---

## 6. Ideas for PersonalBB (Idea -> adoption, effort S/M/L, value H/M/L, risks)

Constraints applied: worker stdlib-only; TypeScript UI with functions auto-registered from `apps/desktop/src/functions/*.ts`;
shared files edited by parallel sessions (BACKLOG claims first); commits only on request.

### A. Metadata and UI
1. One metadata record per function/route as single source of truth (see 1.8) -> add a `meta` dict beside each worker
   module's `ROUTES_GET/POST` (summary, params with enum/choices/dependent options, response columns with unit,
   category, access policy) and a `/api/catalog` route that serves it; derive APIDOC, ASK tools, MCP tools and a coverage
   test from it. Effort M (start with the ~40 routes ASK uses). Value H. Risks: metadata drift; large diffs in shared
   files; must be generated or tested (a test fails if a registered route has no meta, same fix as the Etapa 5 "lost routes").
2. Typed columns with units (percent fraction vs points vs bps vs currency), formatter, `greenRed` render, pinned/hide,
   chart role `time|series|category|excluded` -> worker returns `columns[]` with tables, UI renders and exports
   (CSV/TSV) from it, ASK gets units for free. Effort M. Value H (removes the "0.05 vs 5%" class of bugs; roadmap section 3
   lists W cell issues). Risks: existing hand-rendered functions migrate gradually; keep opt-in.
3. Generalise link groups from "ticker" to named typed channels with defaults (OpenBB `groups`: paramName+type+defaultValue;
   widget lists the groups it follows; `cellOnClick groupBy` renderer to drive a group from a table cell) -> keep A-F colours
   as the group names but let a group also carry date range/country/series id/period. Effort M. Value M (big for
   macro/rates functions that are not ticker-based). Risks: UX complexity; workspace schema migration (localStorage).
4. Recipes as `apps.json`-style templates (`tabs -> layout -> {function, geometry, params, groups}` + `groups`) with a
   validator that drops templates referencing unknown function ids; ship "Analisar empresa", "Revisar carteira",
   "Macro do dia" + let users save/share a workspace as a recipe (JSON). Effort S-M. Value H (roadmap section 3: discovery is
   the largest friction). Risks: low; store geometry as fractions, not pixels; smoke test per recipe (the repo already has
   `pnpm run smoke`).
5. Dependent select options (`optionsEndpoint` + `optionsParams {"symbol":"$symbol"}`) -> `FIN` period/year choices per
   company, `DOCS` filing types, `ECON` series pickers filled from the worker. Effort S-M. Value M. Risks: extra requests
   per keystroke; reuse worker cache.
6. `refetchInterval` per function (false/ms) declared in meta and honored by one scheduler that pauses hidden panels and
   respects source quotas -> Effort S. Value M. Risks: brapi 500k/month quota and Yahoo etiquette: default false, opt-in
   per function.
7. Generic "result panel" renderer (types `table|chart|markdown|metric|news`) so ASK/QL/SNAP can open an ad-hoc panel from
   a validated spec, with `chart_params {chartType,xKey,yKey}` like the MCP artifact. Effort M. Value M-H. Risks:
   validate the spec strictly; never allow HTML/iframe from model output.

### B. MCP and ASK
8. PersonalBB MCP server (stdlib-only) -> a `python -m personalbb_worker.mcp` stdio bridge speaking JSON-RPC 2.0 to the
   worker's HTTP API, tools generated from the catalog (idea 1), plus prompts (recipes) and resources (HELP/APIDOC texts).
   Claude Desktop/Claude Code add it as a stdio server (OpenBB README shows the exact config shape). Effort M for
   stdio, L for Streamable-HTTP/OAuth. Value H (agents query the terminal's data, dogfoods ASK's tool layer).
   Risks: privacy (portfolio/ledger/theses/decisions leave the machine to a third-party LLM) so default-deny; prompt
   injection from news/filings text into the agent (keep read-only, no POST tools); API key leakage via tool results;
   quota burn by agent loops (per-session call budget and rate limiter); needs the UI<->worker token first (roadmap section 5).
9. Default-deny exposure policy shared by ASK and MCP (OpenBB: `mcp_config.expose`, `allowed_tool_categories`
   hard allowlist, `exclude_args`, `enable`) -> `expose: {ask, mcp, private}` in meta; private categories (users, vault,
   sources keys, Jupyter URL, ledger, theses, decisions, alerts) off unless a setting allows them. Effort S. Value H
   (closes the roadmap finding that ASK reaches user list and Jupyter token URL). Risks: none beyond over-blocking.
10. Tool discovery for ASK/MCP: `available_categories`, `search_tools` (stdlib BM25/TF-IDF over name+first sentence),
    `call_tool`, brief descriptions by default, schemas on demand, pinned 15-20 core tools -> lower per-turn tokens
    and better tool choice. Effort S-M. Value M-H (depends on ASK's current tool count which I could not see). Risks:
    extra round-trip latency; search recall; prompt-cache friendliness (keep the pinned list stable).
11. Put valid values and "where to get them" in tool schemas (OpenBB `expose_choices`): enum, per-source lists, and
    "get valid values from tool X with arg Y". Plus system-prompt rules copied from `work_with_server`: empty results are
    not errors, never guess enum values. Effort S. Value M.
12. `run_pipeline` for ASK: chain tool steps server-side so rows never pass through the conversation (fetch prices ->
    compute). PersonalBB compute routes mostly take a ticker, so the gain is smaller; the useful variant is
    "result handles": store a result server-side and let later steps/QL reference it by id. Effort M. Value M.
    Risks: lifetime/cleanup of handles.
13. Skills (on-demand markdown guides, `skill://name/SKILL.md`) for ASK/MCP: "how to read FIN as-filed", "DCF workflow",
    "CVM filings vocabulary", loaded only when needed. Effort S. Value M (smaller static prompt, easier to cache and
    maintain). Risks: stale text; test that referenced tools exist.
14. Structured per-call result envelope `{id, ok, result, error{type,message}}` plus a batch tool for many tickers (OpenBB
    `openbb_batch_dispatch`): errors never raise into the loop, model can retry selectively. Effort S. Value M.
    Risks: bounded concurrency to protect sources.
15. Prompt templates attached to tools ("Associated Prompts") and server prompts with typed arguments = ASK "recipes"
    (Analyse company, Review portfolio) shared with idea 4. Effort S. Value M.

### C. CLI/routines
16. Routines (`RUN name`, `REC`/`STOP`): a routine is a text file of PersonalBB command lines with `$VAR`, `$ARGV[n]`,
    date keywords adapted to the B3 calendar (`$1DAYSAGO`, `$LASTFRIDAY`, `$LASTBUSINESSDAY`), `foreach $$T in A,B ... end`;
    played into the existing shell dispatcher, one panel group per iteration; recorded from `LAST` history; found through
    Ctrl+K and completion. Effort S (pure parser + playback) to M (UI, storage, sync). Value H (recipes with parameters,
    repeatable morning routines). Risks: do not repeat the OpenBB footguns (`#` anywhere kills the line, two variable
    systems); routines must be data (no shell execution); throttle panel openings against quotas; ASK-generated routines
    need a confirm step.
17. Headless CLI `pbb` (stdlib argparse): one-shot JSON line, `--batch` NDJSON, `--list-commands`, `--describe <fn>`
    from the catalog, exit codes 0/1/2, `--format json|tsv|csv` -> usable from cron/Task Scheduler, notebooks and agents,
    and a natural base for the roadmap item "data refresh while the app is closed". Effort M. Value M-H. Risks: duplicates
    APIDOC unless both read the catalog; must use the sandbox helper for any import of `personalbb_worker` in tests (CLAUDE.md rule 1).
18. Results stack / export registry (OpenBB `results -i/-k --export csv,json,xlsx,png`): `LAST` holds only commands; add
    "recent results" with export targets incl. XLSX with sheet name and append/overwrite. XLSX needs a stdlib writer
    (zip+XML, about 150 lines). Effort M. Value M. Risks: XLSX correctness (dates, styles); roadmap notes `excel/PersonalBB.bas`
    was never imported in Excel, so test real Excel.
19. Completion and help generated from metadata: Ctrl+K and the command line complete param values (enums, periods, tickers)
    and `HELP <FN>` is rendered from the same record; provider-narrowed flags (OpenBB rejects flags of other providers at
    parse time) map to "source" options in PersonalBB. Effort S-M. Value M.
20. Settings provenance (`--show-config`: which layer set each value) -> a `STATUS`/`SOURCES` "where did this value come
    from" line (env var vs vault vs default). Effort S. Value L-M.

### D. Desktop, packaging, CI
21. Tray + close-to-tray + "Start at login in background" + single-instance -> enables background alert evaluation (SALT/ALRT)
    and scheduled refresh (README roadmap: data refresh while closed). Effort M. Value H. Risks: persistent process,
    credentials in memory, quota use while idle, user surprise; needs a visible off switch and a resource guard.
22. `tauri-plugin-updater` with minisign pubkey in `tauri.conf.json` and `latest.json` on GitHub Releases, passive install
    on Windows (roadmap section 5 "Atualizacao", M). Effort M. Value H. Risks: private app means a private release host
    (a private GitHub repo does not serve latest.json anonymously; need a small public/obfuscated bucket or
    authenticated endpoint); protect the signing key (CI secret).
23. Code signing in CI with a cloud signer (`sslcom/esigner-codesign` pinned by SHA + secrets) -> concrete route for the
    roadmap's "code-signed installer; SSL.com ~US$129/yr". ODP signs binaries then bundles then signs the installer.
    Effort S + yearly cost. Value M (SmartScreen). Risks: certificate type must support cloud signing (check the OV/EV
    product and individual eligibility; roadmap already notes Azure Trusted Signing excludes Brazilian individuals).
24. Worker log ring buffer + log viewer window + rotation (OpenBB `LogBuffer` + `process-output` event + dedicated window)
    -> fixes roadmap item 5 (no log rotation) and gives users a way to report problems. Effort S. Value M.
25. First-run wizard fed by a source catalog (OpenBB `assets/extensions/provider.json`: `reprName`, `description`,
    `credentials[]`, `website`, `instructions` markdown) + per-key import from `.env`/`.json` with checkbox confirmation
    (api-keys.tsx) -> roadmap section 3 first-run assistant. Effort S-M. Value M-H. Risks: keys must stay in the vault, never
    echoed; import files may contain unrelated secrets: show names only and require explicit selection (ODP does).
26. Golden-file test of the function/route catalog (OpenBB `mock_widgets.json`/`mock_openapi.json` pattern): a JSON snapshot
    regenerated on purpose, so accidental changes to params/columns/units show up in review. Effort S. Value M.
27. Pin third-party GitHub Actions by commit SHA; add `concurrency: cancel-in-progress`, `permissions: contents: read`;
    path-filtered workflows; `detect-secrets` baseline and `nbstripout` (PersonalBB has notebooks) in pre-commit.
    Effort S. Value M. Risks: none.
28. SBOM (CycloneDX npm+cargo) -> only matters if the app ever becomes public (roadmap says it stays private). Effort S.
    Value L.
29. OpenAPI-to-connector codegen / `.spec` files -> PersonalBB connectors are hand-ported and Brazilian sources rarely have
    OpenAPI documents. Effort L. Value L. Not recommended now.
30. Workspace/`widgets.json` compatibility: serving PersonalBB data to OpenBB Workspace as a backend would only need
    `/widgets.json` + `/apps.json` generated from idea 1. Effort M once the catalog exists. Value L-M (Workspace is a
    closed web app; roadmap lists it as a competitor). Risks: CORS and exposing a local API to a web origin, licensing.

### Suggested order
1. Idea 9 (exposure policy) and the UI<->worker token (S, closes real exposure).
2. Idea 1 + 2 (catalog with units), start with ASK's routes.
3. Idea 4 + 16 (recipes and routines): biggest UX gain per effort.
4. Idea 10/11/13/14 (ASK tool design) using the catalog.
5. Idea 8 (MCP stdio) once 1, 9 and the token exist.
6. Desktop: 24 (logs), 22 (updater), 23 (signing), 21 (tray/background).

---

## 7. Things in OpenBB worth NOT copying (risk register)
- `allow_origins=["*"]` default CORS and plain-HTTP localhost API without token (PersonalBB guards Host/Origin; keep that).
- `server_auth` as base64(user:pass) Bearer; `install_skill` (remote write to the server's disk); catch-all "every route is a tool".
- Kill-all-by-port before starting a backend; regex deny-list "sanitizer" for shell commands; CSP `null`; `fs:**` and
  `shell:execute` capabilities; trusting a Miniforge download by size.
- Routine grammar quirks (any `#` drops the line; two variable systems).
- No `readOnlyHint` annotations on tools (PersonalBB's read-only GET API could mark all its MCP tools read-only; I believe
  the MCP spec has tool annotations, from my own knowledge, not from this repo).
- MCP returns full results with no cap: for ASK/MCP add row limits and a "truncated: true, total_rows" marker.

## 8. File index (all under `C:\Users\hypir\Desktop\TerminalSources\OpenBB-ODP`)
- Workspace contract: `openbb_platform\extensions\platform_api\openbb_platform_api\utils\{widgets,openapi,merge_widgets}.py`,
  `app\app.py`, `models\response.py`, `service\{widgets,apps,agents}_service.py`, `assets\default_apps.json`,
  `tests\utils\mock_widgets.json`; real examples `openbb_platform\providers\bls\openbb_bls\assets\apps.json`,
  `providers\sec\openbb_sec\assets\widgets.json`, `providers\tmx\openbb_tmx\routers\{equity,udf}.py`,
  `core\openbb_core\app\model\aggrid.py`.
- MCP: `openbb_platform\extensions\mcp_server\{README.md,openbb_mcp_server\app\{app,discovery,pipeline,artifacts,auth,cli_tools}.py,
  openbb_mcp_server\utils\{fastapi,choices}.py,openbb_mcp_server\models\*.py,openbb_mcp_server\skills\*\SKILL.md}`.
- Desktop: `desktop\README.md`, `desktop\src-tauri\{tauri.conf.json,tauri.windows.conf.json,capabilities\*.json,src\main.rs,
  src\tauri_handlers\{startup,environments,backends,jupyter,credentials,helpers}.rs,src\utils\{process_monitor,command_sanitizer,certs}.rs}`,
  `desktop\src\routes\{backends,environments,api-keys}.tsx`, `assets\extensions\*.json`.
- CLI: `cli\README.md`, `cli\openbb_cli\{cli.py,controllers\{cli_controller,base_controller,script_parser}.py,
  dispatchers\{protocol,spec,http,local,multi}.py,config\{completer,constants}.py,assets\routines\routine_example.openbb}`.
- CI/packaging: `.github\workflows\{build-desktop-win64,release-desktop,test-unit-mcp-server,lint-openbb-platform}.yml`,
  `.pre-commit-config.yaml`, `pytest.ini`, `desktop\src-tauri\scripts\sign.ps1`.
