# Portfolio & risk analytics suite (TEV, ATTR / ATTD, POPT, SCEN GRID)

The suite follows the layout of the terminal "Portfolio & Risk Analytics" screens it was modelled on: TEV (tracking
error), Attribution, Portfolio Optimization, Scenarios and the BI attribution dashboard. The suite views (TEV, ATTR,
SCEN GRID and the other portfolio screens) share the reference frame (`paws.ts`, `pa-frame.css`): a title and Workspace
row (workspace select, favourite, Default, Save Configuration ▾, "Unsaved updates."), "portfolio vs benchmark" tabs (the
current tab sets every view's benchmark, TEV's portfolio too) and the view tabs with their show / hide checkboxes; the
report toolbar starts with "<Navigator> »" and the view's own toggles ("≈ Summary", "Portfolio Commentary »", Column
Set). Workspaces are kept on this computer (localStorage `pbb.pa.ws`). POPT and ATTD are standalone pages, as in the
references. Worker: stdlib only (no new dependency). The formulas are in each module's docstring; this page is the map.

Type: the reference chrome is set in "Avenir Next M for BBG" (titles in its Demi cut). The CSS asks for it by name
(`--pa-font`, `--pa-font-med`, `--pa-font-demi` in `pa-frame.css`), so it is used where it is installed; it is never
bundled (it is Bloomberg's font), a family picked on the FONTS screen wins, and without it the app's sans is used.

| Function | Screen | Worker | Route(s) |
|---|---|---|---|
| `TEV` | Total active risk, Factor % / Idiosyncratic %, ex-ante beta, Top CTEV by factor group / class / security; sub-tabs Overview, Factor Risk, Idiosyncratic, Custom, Historical, Risk Change | `tev.py` | `GET /api/tev`, `GET /api/riskmodel` |
| `ATTR` | Summary boxes (Outperformance with Port / Bmrk bars, Attribution Effects, Top Buckets by Asset Alloc), Exceptions line; Overview = Top/Bottom Contributors by Security Selection (Neg / Pos bars) beside the Attribution Effects table; Portfolio Commentary toggle; sub-tabs Overview, Asset Allocation & Security Selection, Custom | `attribution.py` | `GET /api/attr` |
| `ATTD` | BI page: filter column (label, current value, dropdown), KPI figures, Return Distribution Summary (%), breakdown donut with outside labels, Attribution Effects bars, top / bottom 5 by selection | `attribution.py` | `GET /api/attr` |
| `POPT` | Title · Run · Tasks ▾ · Settings ▾ (description, costs, frontier) · Analyze in TEV; Port / Bmrk / risk model / date / Backtest line; Setup in numbered, collapsible sections (1. Goals, 2. Trade Universes, 3. Constraints with Run Frontier and Long Only, 4. Security Properties with the cash row and a "type or drag codes" row), fields that read as text and edit in place, amber number cells (grey when empty) · Frontier · Backtest · Trades | `optask.py`, `qp.py` | `GET /api/popt/fields`, `/api/popt/tasks`, `/api/popt/task/<name>`, `/api/popt/proposal/<name>`; `POST /api/popt/run`, `/api/popt/frontier`, `/api/popt/backtest`, `/api/popt/task`, `/api/popt/task/<name>/delete` |
| `SCEN GRID` | Scenarios Navigator, Column Set in the toolbar (✎ opens the navigator, "% Wgt" adds the weight columns), grid by class (expandable to securities) with "Tot Rtn %_<scenario>" Port / Bmrk / Diff columns, P&L row; charts and the scenario windows behind "Charts & windows »" | `scengrid.py` | `GET /api/scengrid` |

## The risk model (PBB-BR1, `riskmodel.py`)

A fundamental factor model of B3 equities. Estimation universe, point in time: at each refresh the 100 most traded of
the candidates (today's IBrX 100 and Ibovespa members, today's 200 most traded listed stocks and the names delisted in
the window from imported COTAHIST), by traded value up to that date; fundamentals from CVM DFP/ITR figures received
before the date (`pitshares`), dividend yield from the adjusted over the split-adjusted close. Without the CVM data
the model falls back to today's members and current fundamentals carried back by price, and says so in its notes
and in TEV's Risk Model box (Universe / Fundamentals rows). Factors MKT (market), SPX and USD (observed), B3 economic sectors (constrained dummies) and eleven styles (SIZE, BETA,
MOM, VOL, REV, LIQ, VALUE, EY, DY, PROFIT, GROWTH). Daily cross-sectional WLS (√cap), EWMA factor covariance and specific
variances (half-life 90 sessions), snapshots every 21 sessions for history, risk change and back-tests; cached 12 hours in
kv (`riskmodel:` namespace, public). Known limits: without COTAHIST imports for the window, names delisted in it are
missing (noted); the market cap of a listed name is today's moved back by price (issuance and buybacks ignored);
ranking by brapi traded value understates pre-split volume of names that split.
Foreign holdings (non-BRL) are modelled through SPX and USD; without a B3 sector they are labelled "Exterior" (a bare
code held in USD, such as `AAPL`, counts as a US equity).

## Attribution (`attribution.py`)

Brinson–Fachler by sector, linked over days with Cariño factors; per security: allocation (w_p − w_b)(r_b,s − R_b),
selection (w_p − w_b)(r_i − r_b,s) (interaction included), currency w_p (r_BRL − r_local) in `currency=multi`. Any B3
index of `members` can be the benchmark (`bench=`); IBOV keeps the published index for the total.

## Optimisation (`optask.py`, `qp.py`)

Tasks are saved by name and versioned (`opt_task` table through `namedcases`). Convex part solved by ADMM (OSQP's
scheme, Woodbury solves) on a Ruiz-equilibrated problem with termination measured on the unscaled residuals; frontier
points are warm-started from the previous point (x, duals, ρ), so large risk aversions converge instead of stopping at
`max_iter`; non-convex rules (number of names, minimum holding / trade) by heuristics; trades rounded to
lots (the "*" lot is B3's round lot; foreign assets trade in single shares). Trade limits win over weight bounds they
cannot reach (the asset moves as far as allowed, with a note). Frontier, back-test and runs can take tens of seconds on a
cold cache: the UI gives these calls a 5-minute deadline. The last run of each task is kept in kv (`popt:last:<name>`, personal) and opens in TEV as
`portfolio=proposal:<name>` ("Analyze in TEV").

## Scenarios grid (`scengrid.py`)

Seventeen historical event windows (2008 → 2025 tariffs; Brazilian and global) applied to today's weights with each
security's realised total return over the window (a β-based proxy, shown in italics, when it had no price then; it is
scaled in log space, (1 + index)^β − 1, so a high-β name never falls below −100% in a deep crash), and
factor shocks of PBB-BR1 (presets and custom, optionally propagated through the factor covariance). A class or total
cell is set in italics when proxied securities are at least 10% of its weight on that side; its tooltip lists them all. Column sets:
default, Brazil, crises, rallies, the library (first 12), or a custom pick.

## UI files

`apps/desktop/src/functions/tev.ts`, `attr.ts`, `popt.ts`, `scengrid.ts` (SCEN's `GRID` page), the frame in
`paws.ts` + `pa-frame.css` and `portfolio.ts` (`suiteTabs`, `reportShell`, `regionToggle`, `excLine`), shared charts and
reference blocks in `pachart.ts` + `pa.css` (summary boxes and "label value bar" rows, titled panels, SVG / HTML bars,
donuts, effect bars, line chart with crosshair; colours are tokens, so both themes work), pure helpers in `pacore.ts`
(tested by `tests/pacore.test.ts`). A report superseded while it loads (another command in the same panel) leaves the
panel alone: `reportShell` checks its render's abort signal before writing.

## Exposure policy and registries

`ai_exposure.py`: `/api/tev`, `/api/popt/tasks|task|proposal`, `/api/scengrid` are personal (derived from the ledger
or a saved definition); `/api/riskmodel`, `/api/popt/fields` are public; table `opt_task` personal; kv `popt` personal,
`riskmodel` public. `schema.CATALOGUE` has `opt_task`; `cloudsync.SYNC_TABLES` syncs it like the other saved definitions
(PLAN cases, CIX). Tests: `test_riskmodel`, `test_qp`, `test_tev`, `test_optask`,
`test_scengrid`, `test_attribution` (fixture `pa_fixture.py`, no network).
