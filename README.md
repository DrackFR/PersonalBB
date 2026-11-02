# PersonalBB Terminal

A private, single-user, keyboard-driven research terminal for Brazilian markets (plus US and global coverage),
built from `Personal Bloomberg style terminal blueprint.md`. The blueprint's P0, P1 and P2 feature rows are built
(about 75 functions over free/official data, brapi Pro and optional keyed sources), plus an AI assistant on your own
Anthropic key. It is not affiliated with Bloomberg.

## What works

| Command | What it does | Data |
|---|---|---|
| `PETR4` / `PETR4 DESC` | Company card: CVM registry, CNPJ, sector, quote, 52-week range | CVM cadastro + FCA, brapi |
| `PETR4 FIN [A\|Q] [DRE\|BPA\|BPP\|DFC] [year] [D1–D4] [FILED]` | A = last 4 fiscal years; Q = last 6 quarters incl. the current year (4T derived as year − 9M, marked *); per-column PIT date (DT_RECEB) on hover; FILED = one filing as filed | CVM DFP/ITR, SEC (US) |
| `PETR4 CHART [1M…MAX] [ADJ]` | Candles + volume, dividend-adjusted overlay, base printed on chart | brapi (~3 months free), manual COTAHIST |
| `PETR4 DIV` | Dividends / JCP with cum, payment and approval dates | brapi |
| `PETR4 DOCS` | IPE filings (fatos relevantes, comunicados…) with links | CVM IPE |
| `MACRO BR` / `MACRO US` | Indicator tiles with sparkline, event date, freshness badge | BCB SGS / FRED (key) |
| `SERIES SGS:432` | Chart of any SGS, FRED, Ipeadata (`IPEA:`), IMF WEO (`IMF:NGDP_RPCH.BRA`), PTAX (`PTAX:EUR`) or ECB (`ECB:BRL`) series | BCB / FRED / Ipeadata / IMF / ECB |
| `CROSS [PTAX\|ECB] [USD EUR…] [VAR]` | Cross-rate matrix from one official fixing at a time (never mixed) + the day's PTAX bulletins (open, interim, close; bid/ask, parity) or ECB reference rates; past dates | BCB PTAX (Olinda), ECB EXR |
| `FOCUS` / `FOCUS COPOM` / `FOCUS MENSAL` / `FOCUS IPCA 2027` | Focus report table (4 weeks / 1 week / today, weekly behaviour, respondents, 5-day median), Selic path by Copom meeting vs current target, monthly + 12-month-ahead inflation, daily history of any annual expectation | BCB Focus (Olinda) |
| `CAL [BR\|US] [SEMANA\|MES\|PASSADO] [ALTA\|TODOS]` | Economic calendar in the terminal time zone: IBGE releases, Copom decisions/minutes, Focus, US releases (BLS/BEA/Census/Fed) and FOMC, with prior / Focus consensus / actual | IBGE, BCB, FRED (key), federalreserve.gov |
| `CURVE [BR\|US\|EU]` / `YIELDS` | Yield curves: BR DI1 pré + Tesouro prefixados/IPCA+ + implied inflation; US Treasury nominal/real/breakeven; EU ECB AAA spot; changes vs 1D/1W/1M/1Y. YIELDS = 2y/10y by country | B3 DI1 + Tesouro (brapi Pro), US Treasury, ECB, MoF Japan, Bank of England |
| `CALC SGS:432 - SGS:13522` / `CALC ACC(SGS:433, 12)` | Macro workbench: formulas over any SERIES id (+ − × ÷ ^, YOY, MOM, DIFF, LAG, MA, ACC, ANN, LOG, REBASE), mixed frequencies aligned on the lower one | as the input series |
| `ECON [BR\|US\|ARG\|China\|Mundo]` / `ECON <search words>` | Country statistics (BR ≈30 SGS series, US via FRED, any country = IMF WEO with projections) and a series browser over the BCB open-data catalogue, Ipeadata (~4 000 series) and FRED | BCB, Ipeadata, IMF, FRED |
| `BOND NTN-B 2035` | DU/252 pricing: PU, quote, duration, DV01, flows, scenarios; solve rate from price | in-house engine |
| `SCREEN roe > 15% and dl_ebit < 2` | Screen all ~440 companies with consolidated DFP, per-criterion coverage, missing-data policy | CVM DFP |
| `W [TICKER…]` (`W + X`, `W - X`) | Monitor: last, chg, %1D/%1M/%YTD heat cells, volume, sparklines; click/number links the group | brapi, COTAHIST |
| `PETR4 GD` | Graphic dashboard tiles: price, 1D %chg, 20D avg vol, 30D vol, 52w range, dividends/yield, mkt cap, last filing | brapi, CVM |
| `PETR4 CN` / `NEWS` | Company / market-wide headlines from CVM filings; fatos relevantes in red | CVM IPE |
| `PETR4 CHART 3M VS VALE3` | White line chart, dotted comparison: Base 100 (performance) or Preço (both real prices, same axis); the last choice sticks | brapi, COTAHIST |
| `SOURCES` | Connectors (BR / US / crypto / global: Anthropic, OpenSky, AISStream): status, live test, keys saved to Windows Credential Manager | — |
| `AAPL US DESC`, `BTC CRYPTO CHART`, `ETH-BRL CRYPTO` | Same functions across markets (`.US` = SEC EDGAR + Tiingo, `.CRYPTO` = Coinbase/Binance) | per market |
| `PETR4 CHART 5MIN` (`1MIN 2MIN 15MIN 30MIN 1H 90MIN`, `WEEKLY`, `MONTHLY`) | Intraday bars, live every 60 s (brapi paid token for B3; exchanges for crypto) | brapi, Coinbase, Binance |
| `LEDGER` / `PORT` | Append-only ledger (reversals, never edits), weighted-average cost, realised P&L, MWR | local |
| `IMPORT` | Drop a manually downloaded B3 COTAHIST zip/txt | B3 (manual only) |
| `FONTS` | A font per kind of text (default text, headers, numbers, command line & fields, fixed): installed font by name or your own font file; `:theme terminal\|navy\|dark` | local |
| `HELP`, `HELP FIN`, `LAST`, `STATUS` | Catalogue, history, worker/cache status | — |

### More functions (by area)

| Area | Functions |
|---|---|
| Markets | `WEI` world indices · `GMM` global macro movers (indices, yields in bp, commodities, FX, crypto) · `MMAP` market map sunburst (B3 index by sector, world by region) · `MOST` movers · `GLCO` commodities · `CROSS` FX fixings · `CRYPTO` · `TRA` total return (any market) · `HP` price table · `CGRID` chart grid of a list or index · `SEAS` seasonality · `BETA` · `CORR` · `CLOCK` world clock + weather (Open-Meteo) |
| Company / equity research | `DESC` · `FIN` (ratios, as filed) · `COMP` peers · `DCF` valuation (FCFF; residual income for banks) · `ERN` results calendar · `EST` estimates & surprise · `WACC` · `HDS` holders · `INS` insiders · `MEMB` index members · `RELS` share classes, ADRs, BDRs, debt · `SCREEN` · `ALRT` material facts / 8-K |
| Macro and rates | `MACRO` · `SERIES` · `ECON` · `CAL` calendar · `FOCUS` · `CURVE` · `YIELDS` · `CALC` workbench · `WIRP` implied Copom/FOMC path · `SWAP` · `CENB` Copom/FOMC documents · `VINT` revisions (ALFRED + local capture) |
| Fixed income | `BOND` (DU/252, validated on Tesouro) · `TD` Tesouro Direto · `DEB` debentures, CRI/CRA trades · `FUT` DI1/DOL/WIN |
| Derivatives | `OPT` chains and Greeks · `OBT` option-strategy back-test (real B3 premiums, model fallback) · `HIVG` implied vs realised vol · `SI` short interest / B3 lending |
| Funds | `FII`, `FIIS`, `FUNDS` |
| Portfolio and risk | `LEDGER` · `PORT` · `PERF` (TWR, benchmarks) · `RISK` (VaR/ES, stress) · `ATTR` (Brinson) |
| Quant | `PORTOPT` optimiser · `BTST` back-tester with costs/FX · `FACT` factors (incl. VALUE/EP, point-in-time universe) · `EVTS` event studies · `QL` read-only SQL (✦ ask in plain language) · `NB` notebooks · `SNAP` reproducible snapshots · `APIDOC` local API · `XL` Excel formulas · `notebooks/pbb.py` Python client |
| News and documents | `NEWS` (✦ AI brief) · `CN` · `DOCS` with the as-filed viewer (✦ AI summary and questions with page links) · `NSE` full-text search · `SALT` price/news alerts |
| AI | `ASK` research assistant (Claude), ASKB-style home and threads: answers from the terminal's own data with inline source chips ([Tn]) and dates, suggests screens, workflows, Optimize, attach a ticker or W list; your portfolio stays out unless allowed; daily spend ceiling |
| Tracking | `AIR` aircraft (adsb.lol; OpenSky with written permission) · `SHIP` vessels at BR ports (AISStream key) |

Shell: a desktop of panel windows — each panel is a free window you drag by its header, resize from any edge or corner
and overlap with the others (a click brings it to the front; positions and stacking order are saved per workspace).
Window snapping, like Windows' Snap, is a setting (workspace menu → *Encaixar janelas*, or `:snap on|off`, off by
default): drag a window to a side of the desktop for a half or to a corner for a quarter, or hold Shift to drop it
beside a snapped panel (edges) or swap the two (middle). Snapped windows re-arrange together — the border between two
resizes both, a window dragged away goes back to its free size and its neighbours fill the space, a new panel takes an
empty zone, and Snap Assist offers the free windows for the zones left empty. `LAYOUT 2x2|1+2|3x1|AUTO` arranges every
window (snapped when snapping is on), `LAYOUT CASCADE` cascades them, `LAYOUT 1` shows the active panel alone.
Also: colour-linked groups A–F (a ticker typed in one panel updates the other unpinned panels in its group), pin, back
(`Alt+←`), `Ctrl+1–9`, `F1`, CSV export (`Ctrl+Shift+E`), `Ctrl+C` copies tables as TSV, `:lang pt|en`, `:tz`,
`:alias on` (DES/GP/FA… muscle-memory aliases, off by default).
`DEMO3` is a fictional fixture company for offline testing; it is always labelled FIXTURE.

Launchpad: the top bar has a clock, Save View, the orange `<Add>` command field, link-group squares and view tabs
(`Main`, `Sec Analysis`, `Macro`, plus your saved views). Each component has a dark-grey title bar with the
*Related Functions* (`⁝ PETR4 BZ Equity ▾`) and `≡ Options` menus. A maximised panel (□) shows the red
`90) Actions 91) Output 92) Settings` bar. Type a number + Enter to open those menus, pick a menu item or a numbered
row, or open a bottom-strip headline (`401`…).

### Look and fonts
The default `terminal` theme uses a black background, amber labels, white figures, blue title bands and green/red ticks.
`:theme navy` (Marinho) keeps the black background with navy chrome and light-blue labels; `:theme dark` (Escuro) is black,
greys and white with navy-blue highlights (green/red kept for up/down).
Proprietary terminal typefaces are not shipped. If you are licensed and have such a font installed, the font stack
already tries it first; otherwise use `FONTS` to load a `.ttf/.otf/.woff2` you have rights to (stored locally in
IndexedDB) or name any installed font.

## Run it

Requirements (already on this PC): Python 3.11+, Node + pnpm. Rust is only needed for the desktop window.

```powershell
# terminal A — worker (stdlib only: no venv, nothing to install)
powershell -File scripts\dev.ps1 worker
# terminal B — UI with hot reload at http://127.0.0.1:1420
powershell -File scripts\dev.ps1 web
# or the native window (reuses the worker if running; else starts it)
powershell -File scripts\dev.ps1 desktop
# tests: python unit tests + TypeScript check
powershell -File scripts\dev.ps1 test
```

Optional environment: `BRAPI_TOKEN`, `FRED_API_KEY`, `PERSONALBB_MODE=fixtures` (no network). See `.env.example`.

## Keeping the disk small (blueprint Deliverable 14)

- **No per-edit builds.** UI work = Vite hot reload; worker work = Python from source. No installer unless you run
  `pnpm --dir apps/desktop exec tauri build` on purpose.
- **Shared stores outside the repo:** pnpm content store (`%LOCALAPPDATA%\pnpm\store`, hard-linked into
  `node_modules`), Cargo output in one reusable slot (`%LOCALAPPDATA%\PersonalBB-Dev\slots\1\cargo`, `-Slot 2` only
  for a second parallel native session, guarded by a lock), Vite cache per slot, one shared raw-data cache
  (`%LOCALAPPDATA%\PersonalBB\data`), small sqlite state per checkout/slot.
- **Zero Python dependencies**, so worktrees need no virtualenvs.
- `scripts\dev-storage.ps1 status|plan` reports usage against the budgets (read-only; `plan` is a dry run).
- Worktrees: plain `git worktree add` gives a source-only checkout; run `pnpm install` there only if you work on the UI.

## Installed app and accounts

- **Build the installer:** `powershell -File scripts\package.ps1` (downloads the official Python 3.13 embeddable
  package once, verified by SHA-256, and runs `tauri build`). The installer is a per-user NSIS setup, no admin rights.
- **Accounts (v2, `docs/auth-v2.md`):** username + password, checked against the Supabase project `personalbb`
  (private `pbb` schema, bcrypt cost 12, sessions per computer in Windows Credential Manager, 8-failure lockout,
  60-day idle sessions). **Creating an account needs an activation key** `PBB-XXXXX-XXXXX-XXXXX-XXXXX` that the
  administrator generates in `USERS` → *Chaves de ativação* (N keys of D days, shown once); the key is bound to the
  account and starts an N-day licence. When it expires the app asks for a new key (renewal adds days). Accounts created
  before v2 keep signing in with their personal key and have no expiry. User menu: licence line, *Alterar senha*
  (re-encrypts the key vault and synced settings), *Renovar licença*, *Sair*. `USERS` also sets expiries, issues
  temporary passwords, frees computers, shows events and publishes the version for the update banner.
- Workspaces, W lists and preferences sync between computers, end-to-end encrypted with the vault key.
- A source checkout (`dev.ps1`) never asks for sign-in.

## Robustness and checks

- CI (`.github/workflows/ci.yml`): Python suite, accounts SQL on Postgres 16, UI typecheck/tests/build/boot-JS budget,
  Windows build; a nightly canary (`sidecar/canary.py`) calls the live sources and opens an issue when one breaks.
- `pnpm run budget` (boot JS budget) and `pnpm run smoke` (opens every function in fixtures mode) in `apps/desktop`.
- Worker: routes registered in `app.ROUTE_MODULES` (a test lists any module left out), bounded HTTP pool, schema
  versions, single-flight fetches with retries and per-source circuit breakers, raw-cache size limit (`cachegc`),
  daily SQLite backups (`/api/backup`, restore with `python -m personalbb_worker.backup restore YYYY-MM-DD`),
  cross-site request guard, `/api/diag` redacted support bundle, rotated worker log.

## Not done yet
- **Packaging:** `scripts/package.ps1` signs when `PBB_SIGN_CERT`/`PBB_SIGN_THUMBPRINT` is set, but no certificate has
  been bought yet (Azure Artifact Signing is not open to individuals in Brazil; an IV/OV certificate is); data refresh
  while the app is closed (a scheduled task).
- **B3 order execution:** researched only (`docs/pesquisa-execucao-ordens/`), waiting for a decision.
- **P3 rows:** tax records for Brazil (IRPF/DARF helpers), shared context with other apps, manual credit ratings and
  M&A tags. Consensus estimates, transcripts and evaluated pricing have no free source — see `docs/paid-data-sources.md`.
