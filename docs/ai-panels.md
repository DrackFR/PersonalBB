# AI panels (AF-3): panels the assistant builds from a declarative spec

Contract between the worker and the UI, written by the lead of session "ai-first" on 2026-11-12. An AI panel is a
screen ASK assembles for the user ("build me a panel that tracks PETR4's margins, its dividends and the Brent curve").
The model never writes HTML, CSS or code. It writes a **spec**: a list of blocks, each bound to data the terminal
already serves. The worker validates the spec and fetches the data; the UI draws it with the terminal's own table,
chart and KPI components. A saved panel refreshes without any model call.

Rules that hold everywhere:

- The spec is data. Every string in it is rendered as text (`textContent` / the `md()` DOM builder), never as markup.
- Every data binding goes through the same gate as ASK's own calls (`ai.api_get` / `ai.run_sql`: exposure policy,
  portfolio opt-in, side-effect refusal) **each time it is resolved**, including refreshes long after the panel was
  built. A panel that needs personal data shows "needs the portfolio opt-in" in the affected blocks when it is off.
- Nothing is saved by the model. `build_panel` produces a draft shown in the ASK canvas; the user saves it.
- No model call is made to render or refresh a panel.

## 1. Spec (version 1)

```jsonc
{
  "v": 1,
  "title": "PETR4 — margins and payout",        // text, 1..80
  "description": "…",                           // optional text, ≤ 240
  "security": "PETR4",                          // optional: the panel's security parameter (see {SEC})
  "blocks": [ Block, … ]                        // 1..12
}
```

`{SEC}` inside a `route`, a `command`, a block `title` or the panel `title` is replaced by the panel's security when
the panel is resolved or drawn. `AIP <id> VALE3` opens a saved panel for another security. SQL takes the security as
the named parameter `:sec` (never by text substitution).

### Block (common fields)

| Field | Meaning |
|---|---|
| `id` | `[a-z][a-z0-9_]{0,23}`, unique in the panel |
| `type` | `kpi`, `chart`, `table`, `text`, `function` |
| `title` | optional text ≤ 80 |
| `w` | width in grid columns, 2..12 of 12 (default: kpi 3, chart 6, table 6, text 12, function 6) |
| `h` | `s`, `m` or `l` (default `m`; ignored for kpi and text) |

### Binding (`source` of kpi, chart and table blocks)

Exactly one of:

```jsonc
{ "route": "/api/retstat/{SEC}?period=1Y", "rows": "windows" }   // GET route + path to the rows
{ "sql": "SELECT d, close FROM price_bar WHERE ticker = :sec ORDER BY d", "limit": 300 }
```

`rows` is a **path** into the route's JSON: dotted keys and integer indexes, negative from the end (`items.-1`,
`data.series.0.points`); empty or absent = the whole answer. For chart and table blocks the path must lead to a list
of objects, or to an object of equal-length lists (column-oriented: it is zipped into rows). For a kpi block it must
lead to an object (a list means its last element).

### Types

```jsonc
{ "type": "kpi", "source": Binding, "label": "30d vol", "value": "vol_30d",      // key (or path) inside the row object
  "format": { "type": "number|percent|text|date", "decimals": 1, "unit": "%" },
  "delta": "chg_1d" }                                                              // optional key, shown signed (up/down colour)

{ "type": "chart", "source": Binding, "chart_type": "line|area|bar|scatter",
  "x": "date", "y": ["close", "sma_50"], "units": "R$", "tail": 250 }            // tail: keep the last N rows (≤ 2000)

{ "type": "table", "source": Binding,
  "columns": [ { "key": "ticker", "label": "Ticker", "type": "text|number|percent|date", "decimals": 2, "unit": "" } ],
  "sort": { "key": "ret", "dir": "desc" }, "limit": 50 }                          // ≤ 20 columns, ≤ 500 rows after limit

{ "type": "text", "markdown": "…" }                                               // ≤ 2000 chars; the model's note, static

{ "type": "function", "command": "{SEC} CHART 1Y" }                               // an existing terminal function, embedded live
```

**`scale`** (optional, a finite non-zero number): a multiplier applied to the block's numbers before they are shown —
in a kpi `format` (value and delta), on a chart block (every `y`), or on a table column of type number or percent.
Percent values are expected in percent, so a source that gives a fraction (0.0839) takes `"type": "percent",
"scale": 100`. The resolve result carries the scaled numbers; the UI never sees `scale`.

Chart and table rows are checked with the rules of `ai.clean_chart` / `ai.clean_table` (finite numbers or null, text
clipped). `function` commands pass `ai.clean_command` (no ASK, no RTN, no shell words) and may not be `AIP`.

## 2. Worker (`sidecar/src/personalbb_worker/aipanels.py`)

- `clean_spec(spec) -> dict` — structure only; `ValueError` naming every problem.
- `resolve(spec, *, security=None, allow_portfolio) -> dict` — runs each distinct binding once (in parallel, capped),
  extracts and cleans each block's data. Result (also the body of the data routes):

```jsonc
{ "panel": { "id": "…" | null, "version": 3 | null, "saved": true, "title": "…(with {SEC} applied)", "security": "PETR4",
             "personal": false, "resolved_at": "2026-11-12T04:10:00Z" },
  "spec": Spec,                                  // the cleaned spec, placeholders untouched
  "blocks": { "<block id>": BlockData } }
```

`BlockData` by type — every one may instead be `{ "error": "text", "reason": "personal|refused|not_found|shape|failed" }`:

```jsonc
kpi:      { "value": 46.7, "delta": -1.2 | null, "asof": "2026-11-11" | null, "source": Src | null }
chart:    { …exactly an ai.clean_chart result (kind, chart_type, title, units, x_key, y_keys, data, source?) }
table:    { …exactly an ai.clean_table result (kind, title, columns, rows, source?) }
text:     { "markdown": "…" }
function: { "command": "PETR4 CHART 1Y" }       // placeholders applied, validated
```

`Src` = `{ "route": canonical, "command": "…" | null, "personal": bool, "label": "brapi" | null }` (from `ai.open_spec`
and `ai.provenance`).

- ASK tool **`build_panel`** (`{ "spec": Spec }`, an output tool like `show_chart`): `clean_spec`, then `resolve`. Any
  structural problem, or any data block that fails to resolve, is returned to the model as one error text listing
  each block's problem **with what was found there** (top-level keys of the answer, keys of the first row), so it can
  correct the spec. On success the NDJSON stream gets `{ "type": "panel", "draft": "<16 hex>", …resolve result }` and the
  same object is kept in the turn's `outputs` with `"kind": "panel"`. At most 1 panel per answer.
- A panel the user attaches to a question arrives in `ctx.attach` as `{ "kind": "panel", "id": "…"|null, "spec": Spec }`:
  the worker cleans it and puts the spec in the question's context so the model can edit it (it answers with a new
  `build_panel`; the UI offers "Save as new version" when the draft came from a saved panel).
- Storage: table **`ai_panel`** (`id` 16 hex, `title`, `spec` JSON, `version`, `created`, `updated`, `conv_id`), in
  `schema.CATALOGUE`; class **never** in `ai_exposure.TABLES`. Saving keeps the previous spec in **`ai_panel_version`**
  (`panel_id`, `version`, `spec`, `saved`), last 20 per panel.
- Routes (module appended to `app.ROUTE_MODULES`; all **never** for the model in `ai_exposure.ROUTES`):

| Route | Body / answer |
|---|---|
| `GET /api/aipanel` | `{ items: [{ id, title, description, blocks: n, version, updated, security }] }`, newest first |
| `GET /api/aipanel/<id>` | `{ id, title, version, created, updated, spec }` |
| `GET /api/aipanel/<id>/data?sec=VALE3` | the `resolve` result of the saved spec |
| `POST /api/aipanel/render` | `{ spec, security? }` → the `resolve` result (drafts, previews) |
| `POST /api/aipanel` | `{ spec, id? }` → `{ id, version }` (new, or a new version of `id`); at most 200 panels |
| `POST /api/aipanel/<id>/delete` | `{ ok: true }` |

## 3. UI (`apps/desktop/src/functions/aipanel.ts` + `.css`)

- `panelView(v, result, opts)` draws a resolve result: a 12-column grid of blocks (kit `.card`, `.kpi`, the chart and
  table bodies of `aichart.ts`, `md()` for text, an embedded live function for `function` blocks). A block with
  `error` shows the text in place (kit `.note`), the rest of the panel still draws.
- Function **`AIP`**: `AIP` alone is the Library (saved panels: open, rename, delete, edit with ASK); `AIP <id> [SEC]`
  draws a saved panel with a refresh control. Because the panel is a command, workspaces restore it like any screen.
- ASK: a `panel` event becomes a canvas item (and a reference chip in the answer) with **Save** and **Open as panel**;
  conversations replay it from `outputs`. On a narrow ASK it shows inline as a card with the same buttons.

UI clarifications (aipanel-ui, 2026-11-12):

- `panelView(v, result, opts)` returns `{ el, dispose }`; `dispose` drops the drawing's charts and embedded functions
  (also run when the panel closes). Grid: 12 columns; below 760 px of its own width 6 (`w` ≤ 4 → 3, else 6); below
  440 px one column. `h` is a minimum body height (s 160, m 250, l 390 px); a block beside a taller one grows to the row.
- KPI `format`: `percent` means the value is already in percent units (46.7 → "46,7%"), as for table `percent`
  columns; `number` without `decimals` and |value| ≥ 100 000 is shown compact (483,2 bi / 483.2B); a currency `unit`
  (R$, US$, $, €, £) goes before the figure, any other unit after. `delta` is shown signed in the value's decimals; for
  a `percent` KPI it is labelled "p.p.". The foot shows `asof` and `source.label`.
- Chart and table blocks: header = block `title` (else the data's `title`, else the id), the number of points/rows,
  the source mark (`source.label`, else the route's first segment; plus `asof` when the BlockData carries one — optional,
  not required by §2) and, when `source.command` is set, an "open in a new panel" icon (refused for RTN/ASK/SEAR).
- Error blocks: `error` is shown as text in a kit `.note`; only `reason: "personal"` adds a hint (ASK → Settings →
  portfolio access). Other reasons are not shown.
- Function blocks: the UI parses `command` again and refuses (note in the block) anything that is not a function or
  is RTN, ASK, SEAR or AIP. The embedded function runs in its own View (`functions/embed.ts`, shared with RTN); a click
  inside it opens a new panel only on a user gesture.
- `AIP <id> [SEC]`: the id is the first tail, lower-cased; the security tokens after it go through the command bar's
  market folding (`AAPL US` → `AAPL.US`) and are sent as `?sec=`. The security field in the toolbar re-runs the panel
  with the new tails (workspaces keep the command).
- Drafts: the UI remembers saved drafts in localStorage `pbb.ask.panels.saved` as `{ conv_id: { draft: { id, version } } }`,
  so the stored `outputs` entry must keep `draft`; Save sends `conv_id` when the conversation id is 16 hex. "Save as new version" is offered when the event's `panel.id` is set
  **or** the question that produced it attached a panel with an id (`ctx.attach[{kind: "panel", id}]`): the worker must
  keep `ctx.attach` (with `id`) in the stored user turn for history replay to offer it.
- "Edit with ASK" hands the attachment `{ kind: "panel", id, spec }` (spec as the data / GET route returned it,
  placeholders untouched) to an open ASK through the window event `pbb:ask-attach`, else through sessionStorage
  `pbb.ask.pending.attach` and a new ASK panel (new thread). Nothing is sent until the user types and sends.
- ASK lists `build_panel` among its action tools (no citation number, not in Sources), and `AIP` among the personal
  functions of the screen list (a saved panel is a saved definition): the worker's `ai.py PERSONAL_FNS` should match.

## 4. Not in version 1

Account sync of saved panels; scheduled refresh; panels that span several securities by parameter; AI-computed
columns; whole-workspace generation (AF-4).

## 5. Clarifications made while building the worker (AF-3 worker, 2026-11-12)

Choices where sections 1–2 were silent; the JSON shapes above are unchanged.

- **Cleaned spec = defaults filled.** `clean_spec` returns `w` on every block, `h` on chart/table/function (absent on
  kpi/text), kpi `format` (`{type: "number"}` at least), sql `limit` (default 300, max 2000) and `rows: ""` on route
  sources. `{SEC}`/`{sec}` in a function command is normalised to `{SEC}` and the command upper-cased. Over-long text
  is an error (not clipped); unknown fields are errors. Whole cleaned spec ≤ 16,000 characters of JSON; SQL ≤ 2,000.
- **`:sec` in SQL** is a real bound parameter: `ql.run` / `ai.run_sql` gained `params` (and `run_sql` a `max_rows`),
  values only, so the authorizer and kv filter are unchanged. Only `sec` is bound; any other `:name` fails the block.
  A SQL source using `:sec` (or a route/command/title using `{SEC}`) on a panel without a security gives that block
  `reason: "not_found"` ("precisa de um ativo"); the panel title keeps the literal `{SEC}` then.
- **Column-oriented objects**: the lists of plain values that share the *longest* length are zipped; shorter lists and
  non-list keys are ignored (e.g. `/api/garch/X` → `dates`, `vol`, `rv`, `returns`; `forecast` is left out).
- **Chart rows**: rows without the `x` key (or with x null) are dropped; a y value that is not a finite number becomes
  null; without `tail`, the last 2,000 rows are kept. **Table rows**: sorted (numbers, then text, nulls last), then
  cut to `limit` (default 500); number/percent cells that are not finite numbers become null; object/list cells become
  JSON text. A key missing from *every* row is a `shape` error naming the keys of the first row.
- **Chart/table titles**: BlockData's `title` is the block title with `{SEC}` applied, or `ai.clean_chart` /
  `ai.clean_table`'s fallback ("Gráfico" / "Tabela") when the block has none — the UI may hide the fallback.
- **kpi value**: a finite number, a text (≤ 80 chars, for `format.type` text/date) or null; `delta` a number or null.
  A list at `rows` gives its last element; a `value`/`delta` path that does not exist is a `shape` error.
- **`Src` for SQL sources**: `{route: null, command: null, personal: <reads a personal table>, label: "cache local (QL)"}`.
- **Reasons**: `personal` = refused only for lack of the portfolio opt-in (message mentions ASK → Ajustes);
  `refused` = never-class, unclassified, side-effect or own (`/api/aipanel…`, `ai_panel*`) sources, with or without
  the opt-in; `not_found` = unknown route or missing security; `shape` = path/key/row problems; `failed` = the source
  raised (network, bad SQL…). `panel.personal` is true when any source is personal (resolved or not).
- **build_panel**: a block with reason `personal` is *not* returned to the model as an error (the opt-in is the user's
  choice): the draft is shown with that block's note and the model is told which blocks need the opt-in. Every other
  block error, and every structural problem, comes back as one `rejeitado: …` text (up to 5,000 chars). The panel
  counts toward `MAX_OUTPUTS` (4 charts/tables/panels per answer) and at most 1 per answer
  (`ai.MAX_PANELS_PER_ANSWER`). The event is `{type: "panel", id: <tool_use id>, draft, panel, spec, blocks}` (the
  `id` is the tool call's, like chart/table events); `outputs` keeps the same object with `kind: "panel"` instead of
  `type`. `build_panel` is in `ai.TOOL_NAMES`, so a workflow step may pin it.
- **Attachment**: at most one `{kind: "panel"}` per question; an invalid spec is dropped silently; `id` kept only when it
  is 16 hex. The cleaned spec goes into the context line as compact JSON (`<` escaped as `<`).
- **Routes**: `GET /api/aipanel` also returns `max` (200). "Rename" in the Library = `POST /api/aipanel {id, spec}` with
  the new title (a new version). `POST /api/aipanel` accepts an optional `conv_id` (16 hex) kept on the panel; an
  unknown `id` (any route) answers HTTP 400 `{error: "painel não encontrado"}`; validation errors are 400 `{error}` too. Data routes resolve with the ASK setting `allow_portfolio` at the time of the
  call. `aipanels.versions(id)` lists the kept previous specs (no route yet).
