# PersonalBB Terminal

A private, single-user, keyboard-driven research terminal for Brazilian (and US macro) markets, built from
`Personal Bloomberg style terminal blueprint.md`. This is the **Phase 0–1 core** of the blueprint's roadmap:
the shell and the first end-to-end workflows over free/official data. It is not affiliated with Bloomberg.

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
| `PETR4 CHART 3M VS VALE3` | White line chart, dotted comparison rebased to 100 (`CANDLE` for candles) | brapi, COTAHIST |
| `SOURCES` | Connectors (BR / US / crypto): status, live test, keys saved to Windows Credential Manager | — |
| `AAPL US DESC`, `BTC CRYPTO CHART`, `ETH-BRL CRYPTO` | Same functions across markets (`.US` = SEC EDGAR + Tiingo, `.CRYPTO` = Coinbase/Binance) | per market |
| `PETR4 CHART 5MIN` (`1MIN 2MIN 15MIN 30MIN 1H 90MIN`, `WEEKLY`, `MONTHLY`) | Intraday bars, live every 60 s (brapi paid token for B3; exchanges for crypto) | brapi, Coinbase, Binance |
| `LEDGER` / `PORT` | Append-only ledger (reversals, never edits), weighted-average cost, realised P&L, MWR | local |
| `IMPORT` | Drop a manually downloaded B3 COTAHIST zip/txt | B3 (manual only) |
| `FONTS` | Load your own font file or use an installed font; `:theme terminal\|slate` | local |
| `HELP`, `HELP FIN`, `LAST`, `STATUS` | Catalogue, history, worker/cache status | — |

Shell: 4 panels (`LAYOUT 2x2|1+2|3x1|1`), colour-linked groups A–F (a ticker typed in one panel updates the other
unpinned panels in its group), pin, back (`Alt+←`), `Ctrl+1–4`, `F1`, CSV export (`Ctrl+Shift+E`), `Ctrl+C` copies
tables as TSV, `:lang pt|en`, `:tz`, `:alias on` (DES/GP/FA… muscle-memory aliases, off by default).
`DEMO3` is a fictional fixture company for offline testing; it is always labelled FIXTURE.

Launchpad: the top bar has a clock, Save View, the orange `<Add>` command field, link-group squares and view tabs
(`Main`, `Sec Analysis`, `Macro`, plus your saved views). Each component has a dark-grey title bar with the
*Related Functions* (`⁝ PETR4 BZ Equity ▾`) and `≡ Options` menus. A maximised panel (□) shows the red
`90) Actions 91) Output 92) Settings` bar. Type a number + Enter to open those menus, pick a menu item or a numbered
row, or open a bottom-strip headline (`401`…).

### Look and fonts
The default `terminal` theme uses a black background, amber labels, white figures, blue title bands and green/red ticks.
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

## Not done yet (next roadmap phases)
COTAHIST-based adjusted/total-return history beyond brapi's window,
Supabase/GitHub Actions nightly ingestion, EDGAR/US fundamentals, TWR and risk/attribution, backtesting,
options/futures, ship/aircraft tracking, frozen (PyInstaller) worker — the packaged app currently needs Python
on PATH. The bond engine has internal tests but has **not** yet been validated against Tesouro's worked examples.
