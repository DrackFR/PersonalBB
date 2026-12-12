# PersonalBB UI Design System — 1:1 Bloomberg Terminal Edition (2026-11-24)

PersonalBB implements a high-density, **1:1 Bloomberg Terminal** visual language with two complete themes driven by a single token contract (`apps/desktop/src/design/tokens.css`): **Dark** (default, pure-black `#000000` terminal canvas) and **Light** (`<html data-theme="light">`, clean paper/graphite equivalent with accessible contrast). Every function, shortcut, menu entry, export, and chart works identically across both themes without duplicating CSS rules.

> **Two themes since 2026-12-12 (SEN-2): Moderno and Clássico.** The user picks one in the top bar, ≡ Opções → Tema,
> Configurações or `:theme modern|classic`.
>
> - **Moderno** (`data-theme="dark"`, default): the Sentinel look (black desk, floating rounded panels, uppercase mono
>   titles, outlined green active tabs). Its values are in `design/tokens.css`; every stylesheet the re-skin rewrote
>   (`design/kit.css`, `design/panel.css`, `shell/shell.css`, `shell/wstabs.css`, `shell/search.css`, `screen.css`,
>   `titlebar.css`, `appearance.css`, and the SEN-2 blocks of `functions/charts2.css` / `functions/monitor.css`) is
>   wrapped in `:where(html:not([data-theme="classic"])) { … }` (CSS nesting, zero added specificity).
> - **Clássico** (`data-theme="classic"`): the Bloomberg terminal described in the rest of this document, 1:1 as it was
>   on `main@e54af68`. `design/classic/*.css` are frozen copies of those same files from that commit, wrapped in
>   `:where(html[data-theme="classic"]) { … }` and imported right after their modern twin; `design/classic/tokens.css`
>   holds the old token values. Change them only to fix a difference from the old look. `design/classic/extra.css`
>   hides what only Moderno has (brand lockup, IA chip).
> - `data-theme="light"` is no longer selectable: it remains only as the palette exports force for a print
>   (tear sheet, RMST, panel export). A saved "light" becomes "dark".
> - A new stylesheet that should look different per theme uses the same two wrappers; one that reads only tokens needs
>   nothing.

---

## 1. Core Bloomberg Terminal Tokens (`src/design/tokens.css`)

All component stylesheets read CSS custom properties from `design/tokens.css` (and canvas/SVG/chart code reads them via `design/theme.ts`: `cssVar()`, `tokens()`, `seriesColors()`, `chartTheme()`, `onThemeChange()`).

### Surfaces & Chrome
| Token | Dark (Default) | Light | Role |
|---|---|---|---|
| `--bg-base`, `--bg-panel`, `--bg-sunken` | `#000000` | `#e9e9e6` / `#ffffff` / `#f3f3f1` | Pure-black terminal canvas & panel interior |
| `--bg-desk` | `#232d3b` | `#b9c4d2` | Steel-blue Launchpad desk behind floating panels |
| `--bg-topbar` | `#141414` | `#e3e3df` | Navigation row, filter strips, audio bars |
| `--bg-raised` / `--bg-hover` / `--bg-active` | `#1c1c1c` / `#252525` / `#2e2e2e` | `#f4f4f1` / `#ebebe7` / `#dcdcd7` | Menus, popovers, toolbar bars, hover & active states |
| `--hdr` / `--hdr-text` | `#2b2b2b` / `#d0d0d0` | `#dededa` / `#3a3a38` | Table header rows, section strips, panel title bars |
| `--bb-chrome` / `--bb-modal-bar` / `--bb-modal-text` | `#c4c4c4` / `#c8c8c8` / `#111111` | `#a9a9a4` / `#c8c8c4` / `#111111` | Classic grey window chrome (top tab strip, DOCV header) |

### Signature Terminal Accent Palette
| Token | Dark (Default) | Light | Role |
|---|---|---|---|
| `--bb-amber` / `--bb-on-amber` | `#f29100` / `#000000` | `#ffb547` / `#000000` | Solid amber editable inputs, search fields, active security pill |
| `--bb-amber-text` / `--mnemonic` | `#f59c24` | `#8a4b00` | Amber labels, news headlines, DS facet links, function mnemonics |
| `--bb-redbar` / `--bb-redbar-hi` / `--bb-redbar-border` | `#8b121c` / `#a41a26` / `#4e080e` | `#8b121c` / `#a41a26` / `#5e0b13` | Crimson screen action bars (`Options ▾ \| Export ▾ \| Settings ▾`) |
| `--bb-blue` / `--bb-blue-hi` / `--accent-fill` | `#0b57b5` / `#2b78e4` | `#1c5ccc` / `#164fb3` | Cobalt selection, checkboxes (`Scroll Down For:`, `Show Details`), active tabs |
| `--bb-lime` | `#e0e868` | `#5d6400` | Top-ranked document titles (`DS`), breaking/top-ranked headlines (`TOP`, `NSE`) |
| `--bb-cyan` | `#5cc8ff` | `#0a6a9c` | Clickable ticker tags, entity links (`FIRS`, `DS`, `DOCV`, `BI`) |
| `--bb-yellow` / `--bb-on-yellow` | `#f5cc00` / `#000000` | `#f5cc00` / `#000000` | High-emphasis CTA (`Key Themes`), in-document `<mark>` highlights & scroll gutter ticks |
| `--up` / `--down` | `#29c75a` / `#f03e3e` | `#0a7a3c` / `#c21f26` | Directional market moves (overridden cleanly by `[data-palette="cb"]`) |

### Geometry & Typography
- **Zero rounded corners by default**: `--r-xs`, `--r-sm`, `--r-md`, `--r-lg` are all `0px` and `--r-on: 0`. (Users can still restore rounded corners via Settings → Corners without changing component CSS.)
- **Dense terminal rhythm**: `--h-ctl: 21px`, `--row-h: 20px` (compact `18px`, comfortable `28px`), `--fs: 12px`, `--fs-sm: 11px`, `--fs-xs: 10px`, tabular figures (`font-variant-numeric: tabular-nums`) on all numeric/time columns.
- **Readable editorial surfaces**: `.font-prose` (`--font-prose`) for headlines (`TOP`, `FIRS`), excerpts (`DS`), and white-paper transcripts (`DOCV`).

---

## 2. Signature Bloomberg Chrome Patterns

### A. Slanted / Crisp Folder Workspace Tabs (`shell/wstabs.css`, `--tabstrip*`)
- Light-grey top chrome bar (`--tabstrip: #c4c4c4`) carrying square-edged folder tabs sitting flush on the lower border.
- Inactive tabs use `--tabstrip-tab` (`#9e9e9e`) with black text; the active workspace tab switches to `--tabstrip-on` (`#1b1b1b`) with light text, seamlessly joining the dark navigation row (`--bg-topbar`) below.
- Speed-key favourite shortcuts (`shell/favorites.css`, `.fav-sc`) sit in the command row as 20px beveled grey keys with amber mnemonics (`TOP`, `FIRS`, `DS`, `BI`, `MOST`, `CGRID`, `XSCR`, `ASK`) and `Ctrl+Shift+1…9` hotkeys.

### B. Crimson Action Bars (`screen.ts` `redBar()`, `screen.css` `.fa-bar`)
- Full-width `24px` crimson bar (`linear-gradient(180deg, var(--bb-redbar-hi), var(--bb-redbar))`, bottom border `--bb-redbar-border`) anchoring major terminal screens (`TOP`, `DS`, `BI`, `FIRS`, `DESC`, `FIN`, `NSE`).
- Left side: the security on amber (`secBox()`, `shell/secbox.ts`, `.fa-sec`): a field. A click selects it, typing lists SECURITIES under the bar, Enter loads one in the panel (same function and options); until then it is a `[data-sec]` like any other (right-click, drag). A screen with a list of its own passes `box: secBox({ choices, pick })` (CCRV, ALLQ; W's blank row). Followed by crisp white menu buttons separated by dark `1px` vertical dividers (`Options ▾ | Export ▾ | Settings ▾`, `All Stories | Pages ▾ | Custom Searches | Translate ▾`).
- Right side: screen title (and optional pop-out icon / page indicator). High-emphasis actions (e.g. `Key Themes` on `TOP`) use `--bb-yellow` with black bold text.

### C. Solid Amber Editable Inputs & Pickers (`kit.css` `.field`, `screen.css` `.fa-pick`)
- Every editable text input, search bar, and dropdown selector uses solid amber fill (`--field-bg: #f29100`), sharp black text (`--field-text: #000000`), dark amber border (`--field-border: #7a4900`), and cobalt focus ring (`--focus: #3b78e7`).
- Select pickers append a `16px` dark right cap (`--field-cap`) containing a crisp chevron arrow.
- Examples: `DS` dual side-by-side amber bars (`Search` + `Securities/Lists`), `DOCV` in-document amber search bar with inline match counter (`1/6`) and amber `Automatic ▾` zoom picker, `TOP` `<Narrow>` pill filter bar.

### D. Suggested Functions Bottom Strip (`ds.css` `.ds-sugbar`)
- Docked `26px` strip at the bottom of research/search screens (`--bg-topbar`, top border `--border`) showing uppercase muted label `SUGGESTED FUNCTIONS:` followed by beveled grey shortcut buttons with bold amber mnemonics (`DOCV`, `NSE`, `CN`, `BI`, `FIRS`).
- Clicking any chip navigates the active panel straight into the related workflow while preserving context.

### E. Dual-Surface Document Viewer (`DOCV`)
- Combines dark terminal chrome (grey `DOCV Document Viewer` title bar, multi-doc tab strip, solid amber search bar, beveled grey action toolbar, pure-black left `Search / Home / Annotations / Intelligence` sidebar) with a **crisp white paper reading stage** (`#ffffff` sheet on `#d8d8d8` frame, black editorial text, `#f29100` orange vertical left paragraph border, `#ffe966` yellow search highlights, top synced audio bar, and proportional yellow match tick-marks in the right scroll gutter).

---

## 3. Shared Component Kit & Chart Contract

| Class / Helper | Purpose |
|---|---|
| `.btn` (`.primary`, `.ghost`, `.danger`, `.sm`) | 21px square beveled grey key (`--btn-hi` / `--btn-lo`) |
| `.chip` (`.on`), `.seg` > `button` | Toolbar toggles & segmented choices (active = cobalt `--accent-fill`) |
| `.tabs` > `.tab`, `.bb-folder-tabs`, `tabsRow()`, `.seg[role="tablist"]`, `.ptab` | Folder tabs: charcoal `#464646`, 2 px apart, 5 px slant at the right, the open one `#a19fa1` with black text (`--tab-fill` / `--on-tab`), over a 1 px grey line; numbered when they answer a key. Never a blue tab |
| `subsRow()` (`.fa-subs`) | Sub-tabs: a band in the open tab's grey, flush with it; the open one a square `--bb-blue` block. On their own (no tabs above): a dark row |
| `fitRow()` (`charttools.ts`) | One-line rows: classes added step by step until the row fits; nothing wraps |
| `.field`, `.fa-pick` | Solid amber editable inputs & dropdown pickers |
| `table.grid` (`.lined`, `.stmt`) | Dense 20px tabular grid, `--hdr` headers, `--border-faint` rules, hover `--bg-hover` |
| `.sect`, `.scr-bh`, `.scr-kv` | Section header strips & amber-label / white-value key-value rows |
| `redBar()`, `pickField()`, `tabsRow()`, `numberKeys()` | `screen.ts` Bloomberg header & `<n> <GO>` keyboard helpers |
| `wgrid.ts` + `monitor.css` (`W`) | Watch-list grid: columns as wide as their reference width or widest value (never stretched: the blank last column takes the rest), no leading zero, amber figures, dark text on filled %1D, centred bars on a robust scale, right-click menu on headers |

### Chart & Canvas Rules (`design/theme.ts`)
1. **`lightweight-charts` v5 colors MUST be plain `#rrggbb` or `rgba(...)`** resolved via `cssVar()` — never pass `color-mix()` to `lightweight-charts`.
2. **Repaint on theme toggle**: every canvas, SVG built in TS, or `lightweight-charts` instance subscribes via `onThemeChange()` (or `rebuildOnTheme()`) and disposes its listener in `v.onDispose()`.
3. **Static function metadata**: every `register({ name, aliases?, title, usage, help, render })` call in `src/functions/*.ts` must be top-level with string literals only, uppercase `/^[A-Z][A-Z0-9]{0,9}$/` name, and double-quoted `usage` containing the registered mnemonic.
4. **Workspace templates (`src/wstemplates.ts`)**: `TEMPLATES` retains the 4 core task templates (`earnings`, `macro`, `portfolio`, `deep`), while `BLOOMBERG_PRESETS` (`ALL_TEMPLATES`) adds Bloomberg desk layouts (`launchpad`, `fxrates`, `commodities`, `research`) using only registered function codes.
