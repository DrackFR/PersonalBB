# PBQuant: lists by drag and drop, interactive grids and relative value

This page covers what the terminal and PBQuant Desktop share beyond single securities:

- whole lists dragged between panels and notebook fields;
- the interactive pieces any notebook or published app can use (`pql.ui`);
- the relative-value helpers (`pql.relval`, `pql.bonds`);
- the fixed-income search screens that feed them (SRCH, COMB).

Contract of PBQuant itself: [pbquant.md](pbquant.md). Data items: [pql.md](pql.md).

## 1. Lists by drag and drop

### Where lists come from

A screen that shows a list of securities declares it, and its panel header gets a list handle (⠿):

| Function | List | Kind |
|---|---|---|
| EQS | the screen's result | equity |
| W | the open watch list | equity |
| MEMB | index members | equity |
| PORT | the portfolio's positions | equity |
| DEB | the debentures shown | bond |
| SRCH | the search result | bond |
| COMB | target + issuer + comparables | bond |
| `pql.ui.Grid` | the grid's (filtered) rows | the grid's `kind` |

How to take a list:

- **Drag the handle.** The whole list travels.
- **Click the handle.** A menu offers:
  - other functions that take lists (W new/add, CGRID, FDMT, ERN, DVDCAL, PAIR SCAN, PORTOPT for equities; COMB and SRCH for bonds);
  - "copy one id per line";
  - "copy as a Python list".

Dropping a list on a panel opens the same menu, plus "load the first id here".

Single rows still drag one security, as before.

### What a drag carries

One drag carries the same list in three formats, so every target can read it:

| MIME type | Content | Read by |
|---|---|---|
| `text/pbb-list` | JSON `{v: 1, kind, source, title, items: [{id, name?, kind?}], at}` | terminal panels, `pql.ui.ListField`, `pql.ui.Grid` |
| `text/pbb-ticker` | the id, when the list has exactly one | the old single-security drop |
| `text/plain` | one id per line | any text field, Excel, other programs |

The three readers of this format follow the same rules:

- `apps/desktop/src/listdrag-core.ts` (TypeScript);
- `pql.lists` (Python);
- `pbq/theme/labextension/static/pbqwidgets.js` (the browser, inside JupyterLab and published apps).

The rules:

- **Ids.** Letters, digits and `. - : ^ _ / =`, at most 64 characters.
- **Size.** At most 2000 items.
- **Repeats.** Dropped, case-blind.
- **Pasted Excel tables.** The first cell of each line is kept.

Tauri: every window sets `dragDropEnabled: false`. Otherwise the webview takes file drops and blocks HTML5 drops.

### In a notebook: `pql.ui.ListField`

```python
campo = pql.ui.ListField("Bond List", kind="bond", identify=pq)   # takes drops and paste
campo.ids        # ids as typed or dropped
campo.codes      # identified ids, ISINs resolved to codes, repeats dropped
campo.meta       # {'source': 'SRCH', 'title': 'SRCH ipca 5-10a', 'kind': 'bond', 'count': 14} after a drop
campo.on_change(lambda ids: ...)
```

- **Replace or append.** A drop replaces the list. Ctrl or Shift while dropping appends; `append=True` makes appending the default.
- **`identify=`.** Each id is checked with the worker, and the result shows under the box: "12 identificados · 1 não encontrado: X".
- **How each id is read** (`pql.lists.kind_of` / `identify`):

| Id | How it is read |
|---|---|
| ISIN | Checked with its check digit, then resolved to a debenture code through `/api/deb?q=ISIN&all=1` |
| CUSIP or FIGI | Recognised, then refused (`NO_FREE_ID`): no free source maps them |
| `TESOURO-…` | A Tesouro Direto symbol. One no longer on sale is still found through `/api/tesouro/history` |

## 2. Interactive pieces: `pql.ui`

```python
grade = pql.ui.Grid(df, sec="ID", heat={"z": 3}, formats={"P/L": "x"}, title="Ações")
painel = grade.link(lambda linha: (fig1, fig2, fig3), outputs=3)    # outputs that follow the selected row
matriz = pql.ui.Matrix(z_df, heat=3, fmt="z"); matriz.link(lambda a, b, v: (fa, fb), outputs=2)
graf = pql.ui.PlotPane(); graf.on_click(lambda p: ...); graf.show(fig)
```

- **`Grid`:**
  - Sort by header, a filter box, and row selection by click or ↑ ↓.
  - `heat` colours cells green above `mid` and red below; `reverse` swaps the colours.
  - Rows that carry a security drag it. The ⠿ handle drags the filtered list.
  - `update(data)` keeps the sort and selects the first *visible* row; linked outputs redraw.
- **`Matrix`:** a heat map with clickable cells. Use it for pair matrices and correlations.
- **`PlotPane`:** clickable Plotly points, without `FigureWidget`.
- **`link`:**
  - Output areas that follow a Grid row or a Matrix cell.
  - `render` returns one figure, or a tuple of them.
  - An exception is shown in the first output; the notebook keeps running.

How clicks and drops reach Python:

- **The channel.** The browser script writes `verb|arg|n` into a hidden ipywidgets `Text` (verbs: drop, select, sort, cell, click).
- **No new dependency.** No anywidget, no ipydatagrid, no FigureWidget: ipywidgets and plotly come with the pbquant pack.
- **Without the PBQuant extension** (plain Jupyter, nbconvert), everything still displays. Clicks and drops do nothing.

## 3. Relative value: `pql.relval` and `pql.bonds`

Both modules are stdlib only. They accept a pandas Series, a dict `{date: value}` or `(date, value)` pairs.

### `pql.relval`

| Function | What |
|---|---|
| `series(data)` | Sorted ISO-date pairs. Non-numbers are dropped. |
| `align(a, b, max_gap=10)`, `ratio(a, b)` | As-of alignment of two series (b's last value within `max_gap` days), and a / b. |
| `last_n(data, n, end)` | The last n points up to `end`. |
| `stats(values)` | n, mean, sample std, min, max, last, z, percentile of last. |
| `zscore(data, window, end, min_obs=20)` | z of the last value in the window. z is `None` below `min_obs` points. |
| `rolling_z`, `bands(data, n, ks=(1, 2))` | Rolling z, and mean ± k·std bands for charts. |
| `days_outside(data, window, k, end)` | Days outside ± k std, the current streak and its side. |
| `weighted_z(zs, weights)` | Weighted z. A missing z is dropped and the other weights are rescaled. |
| `cap_weighted(multiples, caps)` | A sector or index multiple as Σcap / Σ(cap / multiple). Non-positive multiples are skipped. |

### `pql.bonds`

| Function | What |
|---|---|
| `indexer(label)` | ANBIMA / SND label → `ipca`, `igpm`, `di_spread`, `di_pct`, `pre` (or None). |
| `ntnb_symbols(maturity)` | Tesouro IPCA+ symbols around a maturity, for the spread over the NTN-B. |
| `diff(a, b)`, `spread(rate, kind, benchmark)` | A − B. Spread over the NTN-B for IPCA+, the rate itself for DI+, empty otherwise. |
| `coverage(a, b, window, end)` | Common dates of two bonds. Check it before computing a z. |
| `pair_matrix(series, window, end, mode="diff" \| "z", min_obs=20)` | Antisymmetric A − B matrix: latest differential or its z, with coverage and notes. |
| `search(pq, q, index, all)`, `tesouro(pq, indexer)`, `pick(rows, years=, with_rate=, kinds=, limit=)` | Build a bond list by issuer, indexer and maturity, sorted by outstanding. |

New data items for these (see [pql.md](pql.md)):

- **Valuation history:**
  - Projected multiples: `pe_fwd`, `ps_fwd`, `ev_ebitda_fwd`, `pb_fwd`.
  - Forward EPS: `eps_fwd`.
  - Trailing multiples: `pe_ttm`, `pb_mrq`, `ps_ttm`, `ev_ebitda_ttm`.
  - Market cap: `mkt_cap_daily`.
- **Debentures:** `deb_ntnb_ref`, `deb_anbima_label`.

**Brazil caveat.** ANBIMA publishes only the last 5 business days. The debenture rate history grows from the worker's own daily collection, so a new installation has a short history. `pair_matrix` and the Bond Pair example report pairs with fewer than `min_obs` common dates and leave their z blank. They never compute a z on too few points.

## 4. SRCH and COMB

| Function | Route | What |
|---|---|---|
| SRCH | `GET /api/srch?q=`, `GET /api/srch/suggest?q=` | Fixed-income search with autocomplete. The data: SND debentures, the ANBIMA rate of the day, the issuer's sector from the CVM register (by CNPJ) and, with `tesouro`, Tesouro Direto. |
| COMB | `GET /api/comb/<code>?window=&n=` | The issuer's other bonds, and comparables. Comparables share the indexer type, are from another issuer, and have a duration within ±35% (same sector first). |

SRCH query words:

| Word | Meaning |
|---|---|
| `ipca`, `di`, `pre`, `igpm` | Indexer |
| `10a` | 9 to 11 years |
| `5-10a` | 5 to 10 years |
| `incentivada` | Law 12.431 |
| `anbima` | Only bonds with an ANBIMA rate |
| `tesouro` | Add Tesouro Direto |
| `todas` | Include matured bonds |
| `setor:x` | Sector |
| `saldo>N` | Outstanding above N, in R$ million |

The remaining words match the issuer, code, ISIN, share ticker or CNPJ. Several codes together list exactly those bonds.

COMB:

- **Rows.** Each row shows the rate differential to the target (target − comparable, in p.p.). Over the local ANBIMA history it adds min, max, mean, std, z and the number of common dates.
- **No rating.** There is no free credit rating source, so there is no rating filter and no rating column.

Both screens declare their result as a list of kind `bond`. It drags onto the Bond List of the Bond Pair Relative Value example. The routes are public data for the assistant (`ai_exposure`).
