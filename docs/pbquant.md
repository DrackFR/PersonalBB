# PBQuant Desktop

PBQuant Desktop is PersonalBB's research environment: JupyterLab with a data library (`pql`), a catalogue of example
notebooks, a project manager and published apps. It is optional: it needs the `pbquant` pack (JupyterLab, ipykernel,
ipywidgets, plotly, voila; needs the `analysis` pack for pandas). The user approved these libraries on 2026-12-02;
they are bundled in the installer, and the setup window asks whether to install PBQuant Desktop.

This file is the contract between the parts. Paths are relative to `sidecar/src/personalbb_worker/`.

## Parts

| Part | Where | What |
|---|---|---|
| Server manager | `pbquant.py` | Starts and stops one Jupyter server per worker, isolated from the user's own Jupyter; routes `/api/pbq/status`, `start`, `stop`, `open` |
| Project store | `pbq_projects.py` | Projects, snapshots, examples catalogue, published apps; routes `/api/pbq/projects…`, `examples…`, `apps…`; stdlib only |
| Boot script | `pbq/boot.py` | Standalone (imports nothing from `personalbb_worker`): puts the pack folders on `sys.path`, then runs JupyterLab or a kernel |
| Server extension | `pbq/lib/pbquant_ext/` | Jupyter server extension: serves the shell at `/pbquant/…` and proxies `/pbquant/api/*` to the worker's `/api/pbq/*` |
| Shell | `pbq/lib/pbquant_ext/static/` | Management Center, Help Center, project frame, app frame (plain ES modules, no build step) |
| Data library | `pbq/lib/pql/` | `import pql` in kernels: query the worker's data, results as pandas DataFrames |
| Examples | `pbq/examples/` | `catalog.json` + one folder per example (`<id>/<notebook>.ipynb`, optional `preview.png`) |
| Theme | `pbq/theme/` | `custom.css` and `overrides.json` for JupyterLab; `voila.html.j2`, the page template of published apps |
| Kernel defaults | `pbq/lib/pbqkernel.py` | Financial DataFrame display and Plotly templates that follow the PBQuant theme |
| Terminal | `apps/desktop/src/functions/pbquant.ts` | `BQNT` (open PBQuant Desktop, install card) and `BQAP` (apps hub, pin to Launchpad) |
| Installer | `apps/setup/` | Option "Install PBQuant Desktop too", which installs the `analysis` and `pbquant` packs from the bundled wheelhouse |

`pbq/lib` is put on the kernel's and the server's `sys.path`, so `pql` and `pbquant_ext` are top-level modules there.
They must not import `personalbb_worker` at module level.

## Folders

Everything lives under `STATE_DIR/pbquant/` (so a dev or test profile never touches the real folder):

```
pbquant/
  work/                 Jupyter's root_dir (what the file browser can see)
    projects/<id>/      one folder per project; <id> is the folder name
    apps/<app_id>/      frozen copy of a project made when it is published
  meta/
    projects.json       {id: {created, origin, published, received, main}}
    apps.json           [{id, title, description, project, notebook, published_at}]
    snapshots/<id>/<snapshot_id>.zip  + index.json
    trash/<id>-<utc>/   deleted projects (never removed automatically)
    outbox/             exported project archives (.pbqz, a zip)
  jupyter/              JUPYTER_CONFIG_DIR, JUPYTER_DATA_DIR, runtime, IPython dir, server registry
```

A project id matches `^[A-Za-z0-9][A-Za-z0-9 _.()\-]{0,79}$`, has no trailing dot or space, and is not a reserved
Windows name. Every path is resolved and must stay inside its root.

## Worker routes

All JSON. Errors are `{"error": message}`: 400 for bad input, 404 for a project, snapshot, example or app that
does not exist, 409 (`"conflict": true`) for a name already taken or a file in use (open in Jupyter), 424 with the
`pack_missing` payload when the pack is not installed.

### Server (`pbquant.py`)

- `GET /api/pbq/status` returns
  `{pack: {id, state, size_mb, sources, requires: [{id, state, size_mb}]}, install_supported, reason, server: null | {state: "up", port, pid, started_at, base, cull_idle_timeout}, work_dir, counts: {projects, apps, examples}}`.
  `state` is one of the packs states (`missing`, `installed`, `system`, `outdated`, `broken`, `installing`,
  `error`); `cull_idle_timeout` is the number of seconds after which an idle kernel is shut down (0 = never). The
  login token is never part of this answer.
- `POST /api/pbq/start {}` starts the server or reuses the running one, waits until it answers, and returns
  `{server, url}`. Status 424 with the `pack_missing` payload when the pack is not available.
- `POST /api/pbq/open {target, id?, lang?, theme?}` is `start` plus a deep link. `target` is `home`, `help`,
  `examples`, `project` (id = project id) or `app` (id = app id). Returns `{url}`; the URL carries the login token, so
  never log it or show it.
- `POST /api/pbq/stop {}` stops the server and its kernels.

The server is one child process of the worker (`python -I pbq/boot.py lab`), bound to 127.0.0.1 on a free port,
with a random token passed in its environment. It reads only the config written in `pbquant/jupyter/` (never the
user's own `~/.jupyter`), offers one kernel, has terminals, the news feed, the update check and the extension
manager turned off, and gets a scrubbed environment (no connector keys). The registration
(`pbquant/jupyter/server.json`) lets a restarted worker find a server that is still running and reuse it; a
process that does not answer to the registered token is never killed unless it is the same interpreter and boot
script.

### Projects (`pbq_projects.py`)

A project object is
`{id, name, bytes, files, modified, created, main, origin, published, snapshots, received}`: `name` equals `id`;
`modified` and `created` are epoch seconds; `main` is the notebook opened first (`null` when the project has none);
`origin` is `null` or `{example: <id>}`; `published` is `null` or `{app_id, at}`; `snapshots` is a count; `received`
is true for an imported project the user has not accepted yet.

- `GET /api/pbq/projects` → `{dir, projects: [...]}` (received ones included, flagged).
- `POST /api/pbq/projects/new {name, example?}` → `{project}`. Without `example`, the project gets one empty
  notebook `<name>.ipynb` with the `pbquant` kernel.
- `POST /api/pbq/projects/rename {id, name}` → `{project}`.
- `POST /api/pbq/projects/duplicate {id, name?}` → `{project}` (default name `<id> (2)`, `(3)`…).
- `POST /api/pbq/projects/delete {id, confirm: true}` → `{deleted, trash}`. Moves the folder to `meta/trash`.
- `GET /api/pbq/projects/snapshots?id=` → `{snapshots: [{id, label, at, bytes}]}`.
- `POST /api/pbq/projects/snapshot {id, label?}` → `{snapshot}`.
- `POST /api/pbq/projects/revert {id, snapshot, confirm: true}` → `{project, saved}`. Takes a snapshot of the current
  state first (`saved`), then replaces the folder's contents.
- `POST /api/pbq/projects/export {id}` → `{path, bytes}` (archive in `meta/outbox`).
- `POST /api/pbq/projects/import {path}` → `{project}` with `received: true`. The archive is checked like any
  untrusted zip (no absolute paths, no `..`, size and entry limits).
- `POST /api/pbq/projects/accept {id}` → `{project}` with `received: false`.

### Examples

An example object is
`{id, title: [pt, en], asset_class, workflow, summary: [pt, en], description: [pt, en], results: [[pt, en]…], features: [[pt, en]…], notebook, preview, level}`.
`asset_class` is one of `equity`, `fixed_income`, `funds`, `fx`, `macro`, `portfolio`; `workflow` is `null` (an
introduction) or one of `security_selection`, `portfolio_construction`, `risk_management`, `trade_execution`;
`description` is Markdown; `preview` is a file name inside the example folder or `null`.

- `GET /api/pbq/examples` → `{examples: [...], asset_classes: [{id, label: [pt, en]}], workflows: [{id, label}]}`.
- `GET /api/pbq/examples/preview?id=` → the preview image (PNG).
- `POST /api/pbq/examples/add {id, lang?}` → `{project}`: copies the example into a new project named after its
  title (`Exemplo - <title>` for `lang: "pt"`, the default; `Sample Notebook - <title>` for `"en"`), numbered if the
  name is taken.

### Apps

An app object is `{id, title, description, project, notebook, published_at}`. Publishing copies the project into
`work/apps/<app_id>/`; publishing again replaces that copy. `app_id` is a slug of the project id (`^[a-z0-9][a-z0-9-]{0,59}$`).

- `GET /api/pbq/apps` → `{apps: [...]}`.
- `POST /api/pbq/apps/publish {project, notebook?, title?, description?}` → `{app}`.
- `POST /api/pbq/apps/unpublish {id, confirm: true}` → `{unpublished}`.

### App pages (Voilà)

A published app is rendered by Voilà inside the same server, with the template `pbquant` that `pbquant.prepare`
writes to `<JUPYTER_DATA_DIR>/voila/templates/pbquant` from `pbq/theme/voila.html.j2`. It is Voilà's `lab` template
with three changes: no CDN (the stock template links an icon font, MathJax and mermaid from the internet; ours uses the
MathJax bundled with Voilà and leaves mermaid out), the PBQuant skin (`pbq/theme/custom.css`, the same file JupyterLab
loads), and no template override from a notebook. `?theme=dark|light` picks the theme.

`pbquant_ext.patch_kernel_channels()` runs when the server extension loads. Without it, a notebook that shows a figure
inside an `ipywidgets.Output` never finished loading as an app in about half of the tries on Windows: Voilà's executor
waited with an endless poll for a kernel reply whose wake-up was lost. The patch polls in 0.25 s slices.
`test_pbq_runtime.RealAppTest` renders such an app 8 times.

## Shell URLs (served by the Jupyter server, same origin as JupyterLab)

| URL | Page |
|---|---|
| `/pbquant/` | Management Center: tabs Projects and Apps |
| `/pbquant/help` | Help Center home |
| `/pbquant/help/examples` | Examples catalogue |
| `/pbquant/help/<section>` | Overview, Data, User Guide, Research, Learn |
| `/pbquant/project/<id>` | Top strip + JupyterLab in an iframe: `/lab/workspaces/<slug>/tree/projects/<id>/<main>` |
| `/pbquant/app/<app_id>` | Top strip + the app in an iframe: `/voila/render/apps/<app_id>/<notebook>` |
| `/pbquant/static/<file>` | The shell's own files |
| `/pbquant/pql/catalog.json` | `pql`'s catalogue of data items, functions and universes (the file `pbq/lib/pql/catalog.json`) |
| `/pbquant/api/<rest>` | Proxy to the worker's `/api/pbq/<rest>` (GET and POST, JSON; the preview image as PNG) |

All of them serve the same `index.html` (a single-page app that routes on `location.pathname`). The query parameters
`lang=pt|en` and `theme=dark|light` are remembered in `localStorage`. The pages need the Jupyter login (token or
cookie); the terminal opens them through `POST /api/pbq/open`.

## `pql` catalogue

`pbq/lib/pql/catalog.json` is what `pql` itself loads to know its data items, and what the Help Center's Data pages
show:

```
{"items":     [{"name", "title": [pt, en], "description": [pt, en], "category", "kind": "point"|"series",
                "params": [{"name", "description": [pt, en], "default"}], "example"}],
 "functions": [{"name", "title": [pt, en], "description": [pt, en], "signature", "example"}],
 "universes": [{"name", "title": [pt, en], "description": [pt, en], "signature", "example"}]}
```

Items also carry `source` (the worker route they map to), `history`, `unit`, `applies_to`, `money` and `provider`; the
top level has `categories` and `version`. The library's reference is [pql.md](pql.md).

## Kernel

The kernel is named `pbquant` (display name "PBQuant Python 3"). Its environment has `PERSONALBB_URL` (the worker
that started it), the state and data dirs and the profile of that worker. `import pql` works without setup.

To run a notebook the way the product does from a dev or test profile (same boot script, `sys.path` and scrubbed
environment), use `scripts/pbq_nbrun.py NOTEBOOK.ipynb [--out EXECUTED.ipynb]`; it refuses to run outside
`PersonalBB-Dev` dirs.

At kernel start `pbq/lib/pbqkernel.py` (run by an IPython startup file that `prepare` writes) makes plotly follow the
PBQuant look: templates `pbquant_dark`, `pbquant_light` and `pbquant` (the theme the kernel started under: the
`theme` of an app's URL, or JupyterLab's theme setting), with transparent backgrounds, and
`plotly.io.templates.default = "plotly_dark+pbquant"` (or `plotly_white+pbquant`). The skin: centred amber titles;
series in white, blue, violet, amber (ink first on the light theme); heatmaps, contours and surfaces take the layout
scales instead of the base template's Plasma (red - yellow - green when the values cross zero, white to blue
otherwise). `plotly.graph_objects.FigureWidget` is not available (it needs `anywidget`, which is not part of the pack):
show a `go.Figure` inside an `ipywidgets.Output`.

### Look of JupyterLab and of the widgets

`pbq/theme/custom.css` re-colours JupyterLab's own dark and light themes (dark-grey chrome around a near-black
notebook, blue for the current tab and the active cell, amber for the first two heading levels) and styles ipywidgets:
amber field descriptions, dark fields with a grey border, grey default buttons, green / cyan / amber / red for
`button_style` `success` / `info` / `warning` / `danger`, the current tab of a `Tab` marked in blue. The file browser's
side tab reads "Files".

Type (user request, 2026-12-02): every PBQuant surface asks first for the family **Avenir Next M for BBG** (Light 300,
Regular 400, Medium 500, Demi 600; bold falls on Demi) and falls back to the previous stacks when it is not installed
on the computer. The font is never shipped or downloaded. It is named in three places: `static/shell.css` (through the
`--font-body` / `--font-prose-user` hooks of `tokens.css`), `theme/custom.css` (`--jp-ui-font-family`,
`--jp-content-font-family`) and `pbqkernel.FONT` (plotly). Code stays in the monospace stack. The terminal itself is
unchanged.

`pbq/theme/overrides.json` adds a **Project** menu before File. Its items are commands that JupyterLab does not have:
the project window registers them (`static/frames.js`) on `window.jupyterapp`, which `LabApp.expose_app_in_browser`
publishes: `pbquant:management-center`, `pbquant:snapshot`, `pbquant:revert`, `pbquant:publish`, `pbquant:export`,
`pbquant:examples`, `pbquant:help`. The dialogs are the Management Center's (`static/actions.js`), shown above the
JupyterLab frame; before a snapshot, revert, publish or export the window runs JupyterLab's `docmanager:save-all`, and
after a revert it reloads the frame. JupyterLab opened outside a project window shows the menu empty.

## Font option (user request, 2026-12-03)

Settings menu (gear) → **Font…**, or **Project → Font…** inside a project: a family and a size (85–140 %) for every
PBQuant surface. `static/fonts.js` owns it:

- The choice is `{family, size}`: family `""` (the default, Avenir Next M for BBG), `"system"` or the name of an
  installed family (a plain name: quotes, commas and CSS punctuation are stripped). The dialog lists the common families
  it finds installed (a canvas width test) and takes any other name as text.
- Shell: `--font-body`, `--font-prose-user` and `--fs-scale` on `<html>` (the hooks of `tokens.css`).
- JupyterLab and published apps: `--pbq-ui-font` and `--pbq-font-scale` on the `<html>` of their document.
  `theme/custom.css` reads them in `--jp-ui-font-family`, `--jp-content-font-family` and the `--jp-*-font-size*`
  variables; the shell sets them on the JupyterLab / app iframe, and `theme/voila.html.j2` sets them itself from
  `localStorage` (`pbquant.font`, `pbquant.fontsize`).
- Persistence and charts: the page's `localStorage` belongs to the server's address, whose port changes with every
  start, so the choice is also written to the `overrides` of JupyterLab's theme settings (`ui-font-family`,
  `content-font-family`, `ui-font-size1` = 12 px × the factor; file under `state/pbquant/jupyter/config`). The shell
  reads it back at load (`loadFont`), and `pbqkernel.font()` reads it at kernel start for the plotly templates (family
  and sizes). A value that is not a plain list of family names, or a size outside 8–24 px, is ignored.

## PBQuant Assistant (user request, 2026-12-03)

An AI panel at the right of a project's JupyterLab (`static/assistant.js`), opened with the **✦ Assistant** button of
the strip or of the notebook toolbar, **Project → PBQuant Assistant**, or the cell context menu (**Explain with
Assistant**, **Fix the error with Assistant**). Public descriptions of the product this environment is modelled on say
its assistant suggests code and, with the user's approval, inserts and runs it in the active notebook, flagging each
action before it reads from or writes to a notebook; this one works the same way.

Worker (`pbq_assistant.py`, stdlib, same key / consent / budget / model settings as ASK in `ai.py`):

```
POST /api/ai/pbq   → NDJSON   (shell: POST /pbquant/api/assistant, passed on as it arrives)
  {text, lang?, session?, context?: {notebook, selection, error}}      a question
  {session, results: [{id, ok, content}]}                             outcome of the actions of the paused answer
  events: status {text} · text {text (markdown)} · actions {session, actions: [{id, name, input}]} ·
          done {session, cost, model, note} · error {error, code?}
POST /api/ai/pbq/forget {session}   → {ok}     (shell: /pbquant/api/assistant/forget)
```

- **Client tools** (`read_notebook`, `insert_cell`, `replace_cell`, `run_cell`): the worker never runs them. The
  answer stops with an `actions` event; the shell shows one card per action with its code and **Allow** / **Deny**,
  runs the allowed ones in JupyterLab through `window.jupyterapp` (the notebook's shared model and the
  `notebook:run-cell` command) and posts the results; a denial, a failure or a missing result goes back as an error
  result. Reads can be allowed for the rest of the conversation; writes and runs are asked every time. So nothing of a
  notebook reaches the model before the user allowed that read (or attached a selection / an error themselves).
- **Server tools** (`pql_describe`, `help_article`): answered from `pbq/lib/pql/catalog.json` and
  `static/help.json`. The system prompt carries a one-line-per-entry pql reference and the Help Center index.
- A conversation is kept in the worker's memory only (4 h idle, 16 conversations, 120 messages), never in the
  database; a failed model call leaves it as it was. Errors before the stream starts are plain HTTP errors: 403
  `consent_required` (accept in ASK → Settings), 400 without a key, 410 `session_expired`.
- Lane: `stream` (every model POST under `/api/ai/`). Usage is recorded as feature `pbq_assistant`.

The **Insert into notebook** button under a code block is the user's own click and inserts below the active cell
without a further question.

## Wordmark and notebook toolbar

The wordmark is text in the product font: **PB** bold, "Quant" medium, "Desktop" light (`core.js brand()`); no
third-party logo or artwork is used. The notebook toolbar has two PBQuant buttons after the cell-type selector
(`theme/overrides.json`, `@jupyterlab/notebook-extension:panel`): **pql Reference** (the catalogue page of the Help
Center) and **✦ Assistant**.

## Project menu: declared by a JupyterLab extension (2026-12-03)

The "Project" menu is no longer in `theme/overrides.json`. JupyterLab 4.6 merges a menu given through the setting
overrides twice (a console warning per item, doubled separators), so the menu is declared in the settings schema of a
hand-written prebuilt extension with no build step: `pbq/theme/labextension/` (`package.json`,
`static/remoteEntry.js` registering the no-op plugin `pbquant:menus`, `schemas/pbquant/menus.json` with
`jupyter.lab.menus`). `pbquant.prepare` copies it to `<JUPYTER_DATA_DIR>/labextensions/pbquant`. Its commands are
still registered by the project window: the ones listed above plus `pbquant:assistant`, `pbquant:pql`,
`pbquant:font` (menu) and `pbquant:explain`, `pbquant:fix` (cell context menu, `overrides.json`).

## Published apps: plotly's `setData` (2026-12-03)

Voilà 0.5.13 hands the outputs a cell shows directly to the renderers as parsed JSON, an object without the `setData`
method of a JupyterLab mime model; plotly's renderer calls it after drawing and logged "t.setData is not a function"
(the figure rendered anyway). The block `html_head_js_logs` of `theme/voila.html.j2` gives those objects the method:
it wraps `JSON.parse` only while the page still has `script[type="application/vnd.voila.cell-output+json"]` tags and
puts the native function back afterwards. Deleting the block only brings the console error back.

## BQuant gaps: lists, linked grids, relative value, SRCH/COMB, sharing (2026-12-12)

Work from `outputs/PBQuant-lacunas-BQuant.md`, in the user's order:

1. **Lists by drag and drop.** Lists travel between the terminal and notebooks (`text/pbb-list`). List handles sit on
   EQS, W, MEMB, PORT, DEB, SRCH and COMB, and `pql.ui.ListField` takes them. See [pbquant-lists.md](pbquant-lists.md).
2. **Interactive grid and linked charts.** `pql.ui.Grid`, `Matrix`, `PlotPane` and `link`, reusable in any notebook or
   published app. No new dependency.
3. **Fundamental Equity Relative Value.**
   - The example `equity-fundamental-value`.
   - The new items `pe_fwd`, `ps_fwd`, `ev_ebitda_fwd`, `pb_fwd`, `eps_fwd`, `pe_ttm`, `pb_mrq`, `ps_ttm`,
     `ev_ebitda_ttm` and `mkt_cap_daily` ([pql.md](pql.md)).
   - `pql.relval`.
4. **Bond Pair Relative Value.**
   - The example `bond-pair-rv`, with `pql.bonds` and the items `deb_ntnb_ref` and `deb_anbima_label`.
   - The coverage of each pair is checked before any z is computed, because the ANBIMA history grows only from local
     collection.
5. **SRCH and COMB.** Fixed-income search with autocomplete, and bond comparables (`fisearch.py`, `functions/fisearch.ts`).
6. **Catalogue and sharing.**
   - Seven more examples: `analyst-estimates`, `peer-multiples`, `credit-score`, `index-replication`,
     `credit-spread-map`, `fx-vol-cone` and `alt-data-signals`.
   - Published apps can be shared with named colleagues through the account. See [pbquant-sharing.md](pbquant-sharing.md);
     the server migration is not applied yet.

## Financial tables

New PBQuant kernels register an IPython HTML formatter for pandas DataFrames. Restart an existing kernel and rerun
the cells to refresh saved output. Ordinary floating-point columns use Brazilian decimal and grouping separators.
Direct PQL results also use catalogue units, including aliased fields. For example, a BRL market cap of
569182000000 displays as `R$ 569,18 bi`, and ROE of 0.264867 displays as `26,49%`. Rates already expressed as
percentages keep their scale. A mixed-currency column has no common currency symbol.

Derived pandas frames use generic formatting to avoid carrying units through arbitrary calculations.
For custom output use `df.style.format(...)` or set `display.float_format` in pandas. Plain text, numeric values,
CSV exports and explicit `df.to_html()` calls are unchanged.
