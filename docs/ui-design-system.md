# PersonalBB UI design system (rewrite of 2026-11-11)

The whole interface is being rewritten to a cleaner, modern terminal look with two themes, **dark** (default) and
**light**. No feature may be lost: every function, command, shortcut, menu entry, export and setting keeps working.
The earlier Bloomberg-style design ("The Terminal" / "Alternative Terminal": amber fields, red action bars, numbered
tabs, square grey buttons) is retired.

This file is the contract between the lead session and every sub-agent. Read it fully before editing.

## 1. Reference images

The user's references (replicate their layout and finish; never copy a product name or logo from them):
`C:\Users\hypir\AppData\Local\Temp\claude\96ec76aae2e18f01\1f41319f-e337-4cda-9c21-55090108d12e\images\<file>` — open
them with the Read tool.

| File | Shows | Applies to |
|---|---|---|
| 1.webp | Full desk: top bar, watchlist, sector table, chart, news, movers, economic calendar, earnings matrix | shell, W, MOST, NEWS, ECO, earnings |
| 2.webp | Market depth ladder (size bars behind figures) | order book / depth tables |
| 3.webp | Journal: left nav, KPI cards, radar, P&L charts, calendar, activity | JOURNAL, PERF-like dashboards, any KPI-card screen |
| 4.webp | Portfolio administration: outlined toolbar buttons, editable grid with bordered cells | LEDGER / portfolio editing, any editable grid |
| 5.webp | Portfolio & risk analytics: page tabs, left "navigator" form, grouped multi-level table | PORT, RISK, ATTR, report-definition screens |
| 6.webp | Live TV | media panels |
| 7.png | Keys: provider cards with status dot and switch | SOURCES, connectors, packs |
| 8.webp | Settings: left nav + sections with label/description left and control right | settings dialog, FONTS, system |
| 9.webp | Command search dropdown: `AAPL EQ DES` mnemonic, title, muted description, Enter key hint | top-bar search, function picker |
| 10.webp / 11.webp | Market map pie and heatmap + gainers/losers | MMAP, GMM, heat maps |
| 12.webp | Equity screener: filter rail left, results table, pager and export bottom | screeners (XSCR, TSCR, GEQS, SEAR) |
| 13.webp | FX matrix: filled green/red cells | CROSS, correlation / matrix tables |
| 14.webp | Grouped monitor with sparklines and collapsible groups | W groups, WEI, perps |
| 15.webp | Chart grid 3×4 | chart grid |
| 16.webp | Company profile: hero, price chart, key-metric columns, competitors, news, ratings | DES / company |
| 17.webp / 18.png | Chart: toolbar on top, legend box, period row at the bottom | CHART and every time-series chart |
| 19.webp | Financials: blue selected tab, statement table with hairlines, key-metrics grid | FIN and statement tables |
| 20.webp | Ownership: tabs, register bar, three stat cards, holders table | ownership, insiders, 13F |

A further reference (not on disk) shows the window: a **workspace tab strip** at the very top (`Main ×  EQR  +`), under
it one row with the command line at the left (`> § TO OPEN SEARCH`) and a centred group of small filled shortcut
buttons (favourite functions) with a star, then the desk of free-floating panels on a near-black background. Each
panel is a bordered box with a one-line title (`● Chart  AAPL`, quote figures at the right for charts) and
pop-out / menu / close icons.

## 2. Design language

- **Monospaced throughout** (bundled JetBrains Mono through `--sans` / `--mono`; the FONTS roles still override).
  Body 12.5 px, tabular figures. No bold walls: weight 400 for values, 500–600 for names and headings.
- **Flat, quiet surfaces.** Desk `--bg-base`, panels `--bg-panel` with a 1 px `--border` and `--r-md` corners. No
  gradients, no inner bevels, shadows only on floating things (`--shadow-pop`, `--shadow-window`).
- **Hierarchy by tone, not colour.** Values `--text-primary`; names/secondary `--text-secondary`; labels, column
  headers and captions `--text-muted`, often UPPERCASE at `--fs-xs` with `--ls-caps`. Colour is reserved for meaning:
  green/red for direction, **blue (`--accent*`) for selection, links, focus and the primary action**, `--warn` for
  stale/attention, `--mnemonic` for function codes.
- **Dense but breathing.** Table rows 22 px, controls 24 px, panel padding 8–10 px. A terminal, not a web page: do not
  inflate. Cards (`--r-lg`) only for KPI tiles, provider rows and dashboards, as in references 3 and 7.
- **Corners are the user's choice.** Settings → Corners → Square (`settings.corners`, `html[data-corners="square"]`)
  sets the four radius tokens to 0 and `--r-on` to 0. Use a radius token; when a literal radius is unavoidable write
  it `calc(Npx * var(--r-on, 1))`, never a bare `Npx`. Only shapes that are round on purpose (dots, spinners,
  pills: `50%`, `999px`) keep a fixed radius.
- **Both themes from one rule set.** Write each rule once with tokens. `[data-theme=…]` selectors are forbidden outside
  `design/tokens.css`; so are literal colours (hex/rgb/named) in component CSS, inline styles and TS — the only
  exceptions are `transparent`, `currentColor`, `inherit`, and data that *is* a colour (a user's drawing colour).
  If a token is missing, ask the lead (do not invent a local hex).
- Numbers that were decorations of the old look (`96) Ações`, `1)` tab prefixes) are no longer displayed; the number
  keys that triggered them keep working (tooltip mentions the key). Row numbers in tables stay where they are used to
  pick a row from the keyboard.

## 3. Tokens

`apps/desktop/src/design/tokens.css` (owned by the lead). System tokens: surfaces `--bg-base/-panel/-raised/-sunken/
-hover/-active`, `--hdr`; lines `--border/-strong/-faint`; text `--text-primary/-secondary/-muted/-faint`, `--hdr-text`;
accent `--accent`, `--accent-fill(-hover)`, `--on-accent`, `--accent-soft`, `--focus`; meaning `--up/--down(-soft)`,
`--heat-up/--heat-down`, `--on-heat`, `--warn(-soft)`, `--mnemonic`, `--fixture`; controls `--btn(-hover/-text)`,
`--field-bg/-text/-border/-ph`, `--seg(-text)`, `--switch-off`; charts `--chart-*`, `--series-1…8`; groups `--g-a…f`;
geometry `--r-xs/sm/md/lg`, `--h-ctl(-lg)`, `--h-row`, `--h-title`, `--h-topbar`, `--gap-desk`, `--pad`; type
`--fs-xs/sm/(base)/md/lg/xl`, `--ls-caps`.

The old token names (`--label`, `--bb-*`, `--c-*`, `--dk-*`, `--editable`, `--select`, `--stale`, `--chrome`,
`--action-*` …) were removed on 2026-11-11 once every screen was converted: nothing may use them.
Later additions: `--bg-desk`, `--bg-topbar`, `--tabstrip*`, `--shortcut*`, `--logo-plate`. Flags and logos: `design/marks.ts`.

TS that paints its own colours uses `design/theme.ts`: `cssVar()`, `tokens()`, `seriesColors()`, `chartTheme()`,
`withAlpha()`, `isLight()`, `onThemeChange()`. Charts and canvases repaint on theme change.

## 4. Shared component kit

Built by the foundation wave in `src/design/` (`base.css`, `kit.css`, `panel.css`) and `src/screen.css`. Function
files use these classes instead of private copies; a function stylesheet holds only what is specific to that screen.

| Class | What |
|---|---|
| `.btn`, `.btn.primary`, `.btn.ghost`, `.btn.danger`, `.btn.sm` | Button: 24 px, `--r-sm`, 1 px `--border-strong`, `--btn` fill; primary = `--accent-fill`; ghost = no border/fill |
| `.ibtn` | Square icon button (24 px, ghost) |
| `.chip`, `.chip.on` | Toggle button in toolbars (kept name): neutral like `.btn.sm`; `.on` = `--accent-fill` / `--on-accent` |
| `.seg` > `button` (`.on`) | Segmented control / tab group as in references 19–20: joined `--seg` blocks, selected `--accent-fill` |
| `.tabs` > `.tab` (`.on`) | Page tabs across a screen (reference 5): text tabs on a `--hdr` strip, selected filled blue |
| `.field` (input, select, textarea), `.field.sm`, `.field.num` | Bordered input: `--field-bg`, 1 px `--field-border`, focus edge `--focus` |
| `.switch` (`input[type=checkbox]`) | Toggle switch (references 7, 12) |
| `.toolbar` (alias of `.ptool`), `.tb-gap`, `.tb-spacer`, `.tb-sep` | One-line control row at the top of a panel |
| `.sect` | Section header strip: caps, muted, on `--hdr` (references 16: "KEY METRICS", "PRICE CHART") |
| `.cap` | Uppercase muted caption text |
| `table.grid` (+ `td.n`, `tr.sel`, `th.sortable`, `.heat-up/.heat-down`, `.up/.down`, `.missing`) | Data table: caps muted header on `--hdr`, 22 px rows, `--border-faint` row lines, hover `--bg-hover`, selected `--accent-soft` |
| `table.grid.lined` | Adds vertical rules between columns (references 4, 12) |
| `table.grid.stmt` | Statement table (reference 19): hairline under each block, indented detail rows muted |
| `.kv` (`dt`/`dd`) and `.kvt` rows | Label left muted, value right primary (reference 16 key metrics) |
| `.card`, `.card-h`, `.kpi` (`.kpi-l` label, `.kpi-v` value, `.kpi-f` foot), `.kpis` grid | Cards and KPI tiles (reference 3) |
| `.badge` (`.fresh/.stale/.fixture/.manual/.error/.ok/.warn/.info`), `.pill`, `.dot` | Status marks |
| `.mn` | Function mnemonic in `--mnemonic` |
| `.empty`, `.err`, `.note`, `.skeleton` | States |
| `.menu` (items, `.mhead`, `hr`, `.ck`, `.dis`) | Popup menus: `--bg-raised`, `--r-md`, `--shadow-pop`, 26 px items |
| `.bar-fill` | Proportional bar behind a figure (reference 2) |
| screen kit (`screen.ts`): `head()`, `redBar()`→ plain toolbar, `tabsRow()`, `subsRow()`, `pickField()`, `boxHead()`, `box()`, `kvRow()`, `kvStrip()`, `pageTabs()` | Same API as before, new look |

## 5. Rules for every agent

1. **Data safety** — `repo/CLAUDE.md` section 1 applies in full (rules 1–7): never touch `%LOCALAPPDATA%\PersonalBB`;
   any Python importing `personalbb_worker` runs only through `python scripts/pbb_sandbox.py …`; never start a worker
   or UI on 1420 / 18100 and never script the user's tab there; never print keys. This is UI work: you should not need
   Python or a worker of your own at all. **Do not start servers.** The lead runs one shared test instance:
   UI `http://127.0.0.1:1447`, worker `127.0.0.1:18147` (`PERSONALBB_PROFILE=test`, fixtures mode, state dir
   `%LOCALAPPDATA%\PersonalBB-Dev\state\test-uirw`, data dir `…\data\test-uirw`). That is the only instance you use.
2. **Dependencies** — add none (no npm package, font, icon set, CDN). If you believe one is needed, stop and report it
   to the lead.
3. **Files** — edit only the files your brief lists. Other agents are editing the rest of the tree at the same time.
   If something outside your files must change, report the exact change to the lead instead of making it. Never edit
   `design/tokens.css`, `BACKLOG.md`, or anything under `sidecar/`. Write files as UTF-8 with LF line endings.
4. **Git** — do not commit, stage, stash, checkout or reset anything. To see how a file looked before the rewrite use
   `git show HEAD:<path>` (read-only).
5. **No behaviour changes** beyond what the brief asks: same commands, same data, same exports, same keyboard
   shortcuts, same `t(pt, en)` texts in both languages (new text gets both languages too).
6. **Checks before you report** (run in `apps/desktop`): `node node_modules/typescript/bin/tsc --noEmit` (errors in
   files that are not yours are another agent's work in progress: list them, do not fix them) and `node --run test`.
   Then look at your screens in both themes with the screenshot helper and read the PNGs:
   `node tests/ui/shot.mjs --out <png> --theme dark|light --cmd "<command>" [--solo] [--click "<css>"] [--w 1600 --h 1000]`
   (see the header of `apps/desktop/tests/ui/shot.mjs`). Save PNGs under
   `C:\Users\hypir\AppData\Local\Temp\claude\96ec76aae2e18f01\1f41319f-e337-4cda-9c21-55090108d12e\scratchpad\shots\<your-agent-name>\`.
   The fixtures worker has little data (ticker `DEMO3` has prices; many live sources are empty): check what renders,
   and say plainly in your report which screens you could only see in their empty state.
7. **Report** — files changed; what you could not verify; anything you need from the lead (missing token, kit class,
   change in someone else's file); features you were unsure how to carry over. Keep it short and factual.

## 6. Kit as built (wave 1) — read `src/design/kit.css` for the exact rules

Additions and deviations from the table in section 4:
- `.btn.lg`, `.btn.open`; `.btn.sm` is 20 px. `.ibtn.on/.open/.sm`. `.chip` also reads `aria-pressed="true"`; `.chips` = wrapping row.
- `.seg` blocks sit 2 px apart; reads `aria-pressed` / `aria-selected`; `.seg.sm`. `.tabs/.tab` reads `aria-selected`.
- `.field.lg`. Text inputs and selects inside `.form`, `.ptool`/`.toolbar`, and class-less ones in `.pbody`, already get
  the field look. `select.dark-select` = field look (`.on` = accent edge).
- `table.grid`: first column primary, `td.lbl` secondary, `td.rn` muted; `tr.sel` has a 2 px accent bar; `tr.alert` is a
  soft red row; `td.up/.down` colour the cell text; `th.n` is right-aligned. `.stmt` rows: `.det` or `.d2–.d4` detail
  (indented, muted), `.sec` block heading, `.tot` total.
- `.kv` values left-aligned (`.kv.r` right); `.kvt` = flex row, first child label, last child value.
- `.card-h` second child = right-hand note. `.kpis.sm/.kpi.sm`. `.pill.up/.down/.warn/.on`. `.dot.warn/.info`.
- `.note` (thin warn edge), `.note.warn` (filled), `.note.info`.
- `.bar-fill`: set `--fill` (0–100%) on the element; `--bar` overrides colour; `.l` grows from the left; `.up/.down`.
- On `--hdr`, `--bg-raised` and `--bg-hover` use `--hdr-text` or `--text-secondary` for small text when contrast matters.
- The end of kit.css has a "function leftovers" section (chart sub-bar, `.ct-*`, `.chart-*`, `.zoom-*`, `.draw-*`, W
  monitor `.wtb/.wmon-*`, `table.grid.mx…`). The agent that owns the function **moves its block into the function's own
  stylesheet** and reports the selectors moved; the lead deletes them from kit.css.
- The retired layers `standard.css`, `compact.css`, `theme-*.css` restyled many function classes (KPI tiles
  `.vol-kpi …`, boxes, buttons). They are gone: a function screen that relied on them must now get its look from the
  kit classes or its own stylesheet. `git show HEAD:apps/desktop/src/standard.css` etc. shows what used to apply.
- Shell classes available to functions: `.acct-btn`/`.acct-in` are legacy — use `.btn`/`.field`.

## 7. Wave 2: converting a function screen (the common brief)

Each wave-2 agent owns a list of `src/functions/*.ts` + `*.css` files. The foundation is done: look at the running
desk first (`node tests/ui/shot.mjs --out … --cmd "DEMO3 FIN"` and `--cmd "DEMO3 DESC"` are the two finished model
screens; read `functions/fin.ts`, `fin.css`, `des.ts` and `screen.ts` as the worked examples, and `design/kit.css`).

For every file in your list:
1. **Inventory first.** Run the function, read its code, and write down every control, tab, menu entry, column, key
   and state it has. Nothing on that list may disappear or change behaviour.
2. **Layout to the reference** that applies (table in section 1), using kit classes: toolbars `.ptool` with `.chip`,
   `.seg`, `.field`, `.btn`; `table.grid` variants; `.sect`, `.kv/.kvt`, `.card/.kpi`; `.note/.empty/.err`. Replace
   private copies of those things (own KPI tiles, own tab strips, own buttons, own boxes) with the kit; keep in the
   function's stylesheet only what is specific to the screen. Old-look artefacts go: amber/orange fields, red bars,
   numbered `N)` labels, slanted tabs, square bevel buttons, ALL-CAPS amber headings, `border-radius: 0`.
3. **Tokens only.** No literal colours in CSS, inline styles or TS (canvas, SVG, chart options): use the system tokens
   and `design/theme.ts` (`cssVar`, `tokens`, `seriesColors`, `chartTheme`, `withAlpha`, `onThemeChange` — charts and
   canvases must repaint when the theme changes). No `[data-theme]` selectors, no checks of the theme name, no legacy
   alias tokens (the grep in section 3 must return nothing for your files). Multi-series palettes use `--series-N`;
   up/down use `--up/--down`; heat cells `--heat-up/--heat-down` with `--on-heat`.
4. **Both themes.** Screenshot each screen in dark and light and read the PNGs: text contrast, borders visible, charts
   legible on the light background, no dark boxes left in light or light boxes in dark.
5. **Leftovers.** If the "function leftovers" section of `design/kit.css` has rules for your screens, move them into
   your function stylesheet (do not edit kit.css) and list the selectors in your report.
6. Shared files (`design/*`, `screen.ts/.css`, `ui.ts`, `panels.ts`, `main.ts`, `shell/*`, `functions/index.ts`,
   another agent's function file) are not yours: report the exact change you need.

The test instance can drop for a moment (a dozen agents save files; Vite reloads): retry a failed shot after ~20 s; if
`http://127.0.0.1:1447` refuses connections for more than two minutes, message the lead. Do not start, build or kill
anything (no `vite build`, no servers, no killing processes).
