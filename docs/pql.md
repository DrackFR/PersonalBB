# pql reference

`pql` is the data library of PBQuant Desktop. In a notebook you describe **what** you want (data items), **for which
securities** (a universe) and **with which parameters**, and you get tidy pandas DataFrames back. It reads the same
data the terminal shows, through the worker's HTTP API.

`import pql` works in a PBQuant kernel without setup: `sidecar/src/personalbb_worker/pbq/lib` is on the kernel's
`sys.path`, and `PERSONALBB_URL` points at the worker that started the kernel.

## Quick start

```python
import pql

pq = pql.Service()                                  # the worker at PERSONALBB_URL
univ = pq.univ.members("IBOV")                      # Ibovespa members today

req = pql.Request(univ, {"Price": pq.data.px_last(), "P/E": pq.data.pe_ratio(), "Sector": pq.data.b3_sector()})
res = pq.execute(req)                               # Response: one ItemResult per item
res["P/E"].df()                                     # DataFrame indexed by ID
res.df()                                            # all items side by side (same as pql.combined_df(res))

# a history: give the item dates=
hist = pq.data.px_last(dates=pq.func.range("-90d", "0d"), fill="prev")
res = pq.execute(pql.Request(["PETR4", "VALE3"], hist))
res[0].df()                                         # index ID, columns DATE and px_last

# the same request as a query string
pq.execute("get(px_last, pe_ratio) for(members('IBOV')) with(dates=range(-1y, 0d), fill=prev)")
```

Help in a notebook:

- `dir(pq.data)` lists the data items (Tab completion works on `pq.data.` and `pq.func.`).
- `help(pq.data.px_last)` or `pql.describe("px_last")` prints the catalogue text (`pql.describe("px_last", "pt")` in
  Portuguese).
- `pql.search("dividend")` finds items, functions and universes by word, in English or Portuguese, ignoring accents.
- `pql.catalog_data()` returns the whole catalogue (`pbq/lib/pql/catalog.json`).

## Service

```python
pq = pql.Service(url=None, timeout=None, transport=None, max_workers=8)
```

- `url`: the worker address. The default is `PERSONALBB_URL`, else `PERSONALBB_WORKER_URL`, else
  `http://127.0.0.1:$PERSONALBB_PORT` (port 18100 when unset).
- `timeout`: seconds per HTTP call (default 60). A first request for fundamentals or debentures can take a minute or
  more while the worker downloads its sources; raise it with `pql.Service(timeout=300)`.
- `max_workers`: how many HTTP calls run in parallel for one request.
- `pq.execute(request)` takes a `pql.Request` or a query string and returns a `Response`.
- `pq.parse(text)` turns a query string into a `Request` without running it.

## Requests

```python
pql.Request(universe, items, with_params=None)
```

- `universe`: a universe (below), a list of ids, or one id as a string (`"PETR4, VALE3"` is split on commas).
- `items`: one expression, a list of expressions (each labelled by its own text, such as `px_last` or
  `pct_chg(px_last(dates=range(-1y, 0d)))`), or a dict `{label: expression}`. Repeated labels get `_2`, `_3`.
- `with_params`: parameters applied to every data item that has them (`dates`, `fill`, `per`, `currency`, `period`,
  `window`, `index`…), unless the item sets the parameter itself. A key that is neither one of the shared parameters
  (`dates`, `fill`, `per`, `currency`) nor a parameter of a requested item raises `QueryError`.

`repr(request)` prints the request as a query string.

## Universes

| Universe | Ids it gives |
|---|---|
| `pq.univ.list(["PETR4", "VALE3"])` | The ids as given. Any id the worker reads: B3 tickers (`PETR4`), US (`AAPL.US`), crypto (`BTC-USD.CRYPTO`), indices (`^BVSP`), macro series (`SGS:432`, `FRED:DGS10`, `IPEA:…`, `PTAX:USD`, `ECB:USD`), Focus (`FOCUS:IPCA`), Tesouro symbols, debenture codes, fund CNPJs. |
| `pq.univ.members("IBOV")` | Members of a B3 index today (B3's portfolio of the day): IBOV, IBXX, IBXL, IBRA, SMLL, MLCX, IDIV, IVBX, IGCX, IGCT, IGNM, ITAG, ICO2, ISEE, IFNC, IMAT, INDX, ICON, IEEX, UTIL, IMOB, IFIX, AGFS, BDRX. |
| `pq.univ.members("IBOV", asof="2024-06-28", version=12, observations=13)` | The basket of a past date, frozen in LAB 01 (`version`), with values audited in LAB 02 (`observations`). `basis="official"` (default), `"reconstructed"` or `"custom"`. No current route is read and it cannot be combined with a current universe. See [lab.md](lab.md). |
| `pq.univ.series(["SGS:432", "PTAX:USD"])` | Same as `list`, for macro series. |
| `pq.univ.eco("BR", relevance=None)` | Economic indicators (`ECO:BR:IPCA`…) of a country (`"BR"`, `"US"`, `"JP"`…) or region (`"ALL"` = Brazil + US, `"GLOBAL"`, `"EU"`, `"UK"`). Includes the official CAL releases, the SURP archive and, outside Brazil and the US, recent market-calendar rows. `relevance=4` keeps indicators with four bars. `pq.univ.eco(["BR:IPCA", "US:CPI"])` takes chosen indicators. |
| `pq.univ.tesouro(kind=None, indexer=None)` | Tesouro Direto symbols from `/api/tesouro`; filter by `kind` (`LTN`, `NTN-F`, `LFT`, `NTN-B`, `NTN-B-P`, …) or `indexer` (`prefixado`, `ipca`, `selic`). |
| `pq.univ.debentures(q="", index=None, all=False)` | Debenture codes found by the DEB search (issuer name, code, share ticker or CNPJ); `index="IPCA"` / `"DI"`; `all=True` includes matured issues. At most 300 codes. |
| `pq.univ.curve("DI1")` | Today's DI1 contracts (`DI1F27`…); `curve("TD")` gives the Tesouro symbols on the CURVE BR table. |
| `pq.univ.funds(["07.593.972/0001-86"])` | Funds by CNPJ; punctuation is removed. |
| `pq.univ.portfolio()` | Tickers of the open positions in your ledger (LEDG). |

Combining and filtering:

```python
big = pq.univ.members("IBOV").filter(pq.data.market_cap() > 1e10)   # keeps ids where the condition is true
both = pq.univ.members("IBOV") & pq.univ.members("IDIV")             # intersection
more = pq.univ.members("IBOV") | ["AAPL.US"]                          # union (keeps the left order)
rest = pq.univ.members("IBXX") - pq.univ.members("IBOV")              # difference
```

A filter condition must give one value per security (a point expression). It uses the items' own parameters: the
request's `with_params` do not apply to it. Ids compare without regard to case in set operations. Filtering needs
pandas.

## Data items

Each item is a function on `pq.data` that takes named parameters: `pq.data.pe_ratio(period="quarterly")`.

- **point** items give one value per security.
- **series** items give one value per security and date.
- items marked **point + history** give a point value, or a series when you pass `dates=`.

Parameters shared by many items:

| Parameter | Values | Meaning |
|---|---|---|
| `dates` | `range(start, end)`, or one start date (end = today) | Window of a history. Dates are ISO (`2024-01-31`) or relative to the day the request runs: `-90d`, `-2w`, `-6m`, `-1y`, `0d` (today). |
| `fill` | `na` (default), `prev` | `prev` repeats each security's last value on the dates where another security of the universe has data. Values before a security's first observation stay empty. |
| `per` | `D` (default), `W`, `M`, `Q`, `Y` | Periodicity. Price items are resampled by the worker (open = first, high = max, low = min, volume = sum, others = last). Other items keep the last observation of each period, dated by that observation. |
| `currency` | `BRL`, `USD`, `EUR` | Converts money items at the PTAX selling rate (BCB) of each observation date, or the last fixing before it. The source currency is inferred from the id: B3 tickers are BRL; `.US`, `.CRYPTO` and `-USD` ids are USD; other ids (macro series, indices) are not converted and get an error. |

### Prices

| Item | Kind | Parameters | Unit | What |
|---|---|---|---|---|
| `px_last` | point + history | `dates`, `fill`, `per`, `currency` | currency of the security · unit of the series | Last close. With dates, the history of closes. For macro series (SGS:, FRED:, PTAX:…) it is the observed value; for Focus (FOCUS:IPCA) it is the median. |
| `px_open` | point + history | `dates`, `fill`, `per`, `currency` | currency | Opening price. |
| `px_high` | point + history | `dates`, `fill`, `per`, `currency` | currency | Session high. |
| `px_low` | point + history | `dates`, `fill`, `per`, `currency` | currency | Session low. |
| `px_volume` | point + history | `dates`, `fill`, `per` | shares | Traded volume (shares / contracts); weekly/monthly = sum. |
| `px_adj` | point + history | `dates`, `fill`, `per`, `currency` | currency | Adjusted close: B3 for cash distributions; US by Tiingo's adjClose; crypto = close. |
| `px_date` | point | — | ISO date | ISO date of the last observation. |
| `chg_net_1d` | point | — | currency · unit of the series | Last value minus the previous one. |
| `chg_pct_1d` | point | — | percent points | Percent change of the last value over the previous one, in points (1.5 = 1.5%). |
| `high_52w` | point | `currency` | currency | High of the last 252 sessions (crypto: 365 days). |
| `low_52w` | point | `currency` | currency | Low of the last 252 sessions (crypto: 365 days). |
| `name` | point | — | text | Name of the security, index or series. |
| `crncy` | point | — | text | ISO code of the trading currency. |
| `unit` | point | — | text | Unit of a macro or Focus series. |

### Returns

| Item | Kind | Parameters | Unit | What |
|---|---|---|---|---|
| `tot_return` | point | `window` | fraction (0.05 = 5%) | Return over the period with distributions reinvested. |
| `px_return` | point | `window` | fraction (0.05 = 5%) | Price-only return over the period. |
| `dvd_contrib` | point | `window` | fraction (0.05 = 5%) | Total return minus price return. |
| `tot_return_ann` | point | `window` | fraction per year | Total return per year (periods of 1 year or more only). |
| `volatility` | point | `window` | fraction (0.05 = 5%) | Annualised volatility of daily returns over the period. |
| `max_drawdown` | point | `window` | fraction (0.05 = 5%) | Largest peak-to-trough fall over the period. |
| `tot_return_index` | series | `dates`, `fill`, `per` | index (base 100) | Total-return index (distributions reinvested), 100 on the window's first day. |

### Fundamentals (FIN RAT)

| Item | Kind | Parameters | Unit | What |
|---|---|---|---|---|
| `gross_margin` | point | `period` | fraction | Gross profit ÷ revenue. |
| `ebit_margin` | point | `period` | fraction | EBIT ÷ revenue. |
| `net_margin` | point | `period` | fraction | Net income ÷ revenue. |
| `roe` | point | `period` | fraction | Net income (annualised) ÷ equity. |
| `roa` | point | `period` | fraction | Net income (annualised) ÷ total assets. |
| `gross_debt` | point | `period`, `currency` | currency units | Short- and long-term borrowings. |
| `cash` | point | `period`, `currency` | currency units | Cash, equivalents and financial investments. |
| `net_debt` | point | `period`, `currency` | currency units | Gross debt minus cash and investments. |
| `net_debt_to_equity` | point | `period` | multiple | Net debt ÷ equity. |
| `net_debt_to_ebit` | point | `period` | multiple | Net debt ÷ annualised EBIT. |
| `current_ratio` | point | `period` | multiple | Current assets ÷ current liabilities. |
| `market_cap` | point | `period`, `currency` | currency units | Shares outstanding × last price, in FIN RAT's newest column. |
| `pe_ratio` | point | `period` | multiple | Price ÷ trailing 12-month earnings per share. |
| `pb_ratio` | point | `period` | multiple | Market cap ÷ book equity. |
| `ev_ebit` | point | `period` | multiple | Enterprise value ÷ trailing 12-month EBIT. |

### Multiples (brapi Pro)

| Item | Kind | Parameters | Unit | What |
|---|---|---|---|---|
| `ev` | point | `currency` | currency units | Market cap + net debt (brapi). |
| `ev_ebitda` | point | — | multiple | Enterprise value ÷ EBITDA (brapi). |
| `ev_revenue` | point | — | multiple | Enterprise value ÷ revenue (brapi). |
| `roic` | point | — | fraction | Return on invested capital (brapi). |
| `ebitda_margin` | point | — | fraction | EBITDA ÷ revenue (brapi). |
| `net_debt_ebitda` | point | — | multiple | Net debt ÷ EBITDA (brapi). |

### Third-party estimates

| Item | Kind | Parameters | Unit | What |
|---|---|---|---|---|
| `target_price` | point | `currency` | currency | Mean analyst target price (third-party, via brapi). |
| `target_upside` | point | — | fraction | Mean target ÷ price − 1 (third-party, via brapi). |
| `analyst_count` | point | — | count | Analysts covering the stock (third-party, via brapi). |
| `recommendation` | point | — | text | Consensus recommendation (third-party, via brapi). |

### Valuation history and projections

Daily series for one stock (or a B3 index, for `pe_ttm`). They are the same fields as the chart (GP / FA). They are
meant for z-scores against the stock's own history, its sector and its index (`pql.relval`, the Equity Fundamental
Value example). Point = last value; with `dates`, the series. `tenor`: `1BF` (12 months forward, default), `1FY`, `2FY`.
`meta['method']` says when a value comes from the worker's model instead of the consensus.

| Item | Kind | Parameters | Unit | What |
|---|---|---|---|---|
| `pe_fwd` | point + history | `dates`, `fill`, `per`, `tenor` | multiple | Price ÷ estimated EPS. The consensus is Yahoo's plus the app's own snapshots; without a consensus, the implied model (trailing EPS × growth). |
| `ps_fwd` | point + history | `dates`, `fill`, `per`, `tenor` | multiple | Market cap ÷ estimated revenue. |
| `ev_ebitda_fwd` | point + history | `dates`, `fill`, `per`, `tenor` | multiple | Model: trailing EV/EBITDA × (forward P/Sales ÷ trailing P/Sales). No free source publishes estimated EBITDA. |
| `pb_fwd` | point + history | `dates`, `fill`, `per`, `tenor` | multiple | Model: price ÷ book value a year ahead (book per share + estimated EPS × (1 − payout); payout from the 12-month dividend yield, else 25%). |
| `eps_fwd` | point + history | `dates`, `fill`, `per`, `tenor`, `currency` | currency per share | Estimated EPS, stepping at each revision. |
| `pe_ttm` | point + history | `dates`, `fill`, `per` | multiple | Price ÷ trailing 12-month EPS known on the date (point in time). For B3 indices: the members' aggregate P/E. |
| `pb_mrq` | point + history | `dates`, `fill`, `per` | multiple | Price ÷ book value per share of the last quarter known on the date. |
| `ps_ttm` | point + history | `dates`, `fill`, `per` | multiple | Market cap ÷ trailing 12-month revenue. |
| `ev_ebitda_ttm` | point + history | `dates`, `fill`, `per` | multiple | Enterprise value ÷ trailing 12-month EBITDA. |
| `mkt_cap_daily` | point + history | `dates`, `fill`, `per`, `currency` | currency | Daily price × shares known on the date: the weight of a market-cap-weighted sector aggregate (`pql.relval.cap_weighted`). |

### Distributions

| Item | Kind | Parameters | Unit | What |
|---|---|---|---|---|
| `dvd_yield_12m` | point | — | fraction | Cash distributions of the last 12 months ÷ last price. |
| `dividends` | series | `dates`, `currency` | currency per share | Cash distributions by ex date: gross amount per share (B3 interest on equity before tax), with type, payment date and cum date. |

### Classification

| Item | Kind | Parameters | Unit | What |
|---|---|---|---|---|
| `sector` | point | — | text | Business sector from CVM's company registry. |
| `cnpj` | point | — | text | The company's CNPJ. |
| `isin` | point | — | text | ISIN code of the security. |

### B3 indices

| Item | Kind | Parameters | Unit | What |
|---|---|---|---|---|
| `index_weight` | point | `index` | fraction | Weight in the index in B3's portfolio of the day. |
| `b3_sector` | point | `index` | text | Sector of B3's sector classification (index members). |
| `b3_subsector` | point | `index` | text | Subsector of B3's sector classification. |
| `index_qty` | point | `index` | shares | Theoretical quantity in the index portfolio. |

### Macro and Focus

| Item | Kind | Parameters | Unit | What |
|---|---|---|---|---|
| `focus_mean` | point + history | `ref`, `base`, `dates`, `fill`, `per` | unit of the indicator | Focus: mean of the forecasts for the indicator (id FOCUS:IPCA, FOCUS:SELIC…); the median is px_last. With dates, the weekly history. |
| `focus_sd` | point + history | `ref`, `base`, `dates`, `fill`, `per` | unit of the indicator | Focus: standard deviation of the forecasts for the indicator (id FOCUS:IPCA, FOCUS:SELIC…); the median is px_last. With dates, the weekly history. |
| `focus_min` | point + history | `ref`, `base`, `dates`, `fill`, `per` | unit of the indicator | Focus: minimum of the forecasts for the indicator (id FOCUS:IPCA, FOCUS:SELIC…); the median is px_last. With dates, the weekly history. |
| `focus_max` | point + history | `ref`, `base`, `dates`, `fill`, `per` | unit of the indicator | Focus: maximum of the forecasts for the indicator (id FOCUS:IPCA, FOCUS:SELIC…); the median is px_last. With dates, the weekly history. |
| `focus_respondents` | point + history | `ref`, `base`, `dates`, `fill`, `per` | unit of the indicator | Focus: respondents of the forecasts for the indicator (id FOCUS:IPCA, FOCUS:SELIC…); the median is px_last. With dates, the weekly history. |

### Economics: releases and surprises

The ids are economic indicators: `ECO:BR:IPCA`, `ECO:US:CPI`, `ECO:US:PAYROLL`, `ECO:BR:COPOM`, or
`ECO:<country>:TV:<TITLE>` for a row of the market calendar. `pq.univ.eco('BR')` lists a country's.

```python
eco = pq.data
res = pq.execute(pql.Request(pq.univ.eco("ALL", relevance=4), {
    "date": eco.eco_release_date(), "period": eco.eco_period(), "survey": eco.eco_survey(),
    "actual": eco.eco_actual(), "surprise": eco.eco_surprise(), "z": eco.eco_surprise_z(),
    "next": eco.eco_next_date(), "next_survey": eco.eco_next_survey()}))
pql.combined_df(res)

# surprise history of two indicators
pq.execute("get(eco_surprise_z(dates=range(-3y, 0d))) for(eco(['BR:IPCA', 'US:CPI']))")[0].df()
```

| Item | Kind | Parameters | Unit | What |
|---|---|---|---|---|
| `eco_name` | point | `lang` | text | Name of the economic indicator. |
| `eco_country` | point | — | text | Country of the indicator (ISO-2). |
| `eco_release_date` | point | `asof` | ISO date | Date of the latest release that already has a value. |
| `eco_release_time` | point | `asof` | UTC date-time (YYYY-MM-DDTHH:MM:SSZ) | Release time in UTC (empty when the source publishes no time). |
| `eco_release_local` | point | `asof` | local date-time (YYYY-MM-DD HH:MM) | Release time in this computer's time zone. |
| `eco_period` | point | `asof` | text | Reference period of the release (month, quarter, meeting). |
| `eco_survey` | point + history | `asof`, `dates`, `fill` | unit of the indicator | Consensus before the release: Focus, else TradingView, else ForexFactory (the source's median or forecast; snapshot taken before the release time). With dates, per release. |
| `eco_survey_source` | point | `asof` | text | Source of the consensus used. |
| `eco_actual` | point + history | `asof`, `dates`, `fill` | unit of the indicator | Released value (first print). With dates, per release. |
| `eco_prior` | point + history | `asof`, `dates`, `fill` | unit of the indicator | Prior value, as the calendar showed it at the release. With dates, per release. |
| `eco_revised` | point + history | `asof`, `dates`, `fill` | unit of the indicator | Revised value: the prior shown with the next release of the same indicator (equal to the actual = not revised; empty for the latest release). |
| `eco_surprise` | point + history | `asof`, `dates`, `fill` | unit of the indicator | Surprise: actual − survey (only when the units agree). With dates, per release. |
| `eco_surprise_z` | point + history | `asof`, `dates`, `fill` | standard deviations | Standardised surprise: surprise ÷ sample standard deviation of the indicator's EARLIER surprises (at least 8; no look-ahead). |
| `eco_relevance` | point | — | 1 to 4 | Calendar relevance in bars. Four bars is the highest level. Archived releases with only legacy importance use importance + 1. |
| `eco_unit` | point | — | text | Unit of the indicator's values. |
| `eco_next_date` | point | — | ISO date | Date of the next scheduled release. |
| `eco_next_time` | point | — | UTC date-time (YYYY-MM-DDTHH:MM:SSZ) | UTC time of the next release. |
| `eco_next_local` | point | — | local date-time (YYYY-MM-DD HH:MM) | Time of the next release in this computer's time zone. |
| `eco_next_period` | point | — | text | Reference period of the next release. |
| `eco_next_survey` | point | — | unit of the indicator | Current consensus for the next release. |

What the numbers are:

- **Survey** is the consensus the terminal's SURP compares each release with: the Focus median for the Brazilian
  indicators Focus covers, otherwise the forecast of the market calendars (TradingView, then ForexFactory). SURP
  stores it before the release time, so it does not change afterwards. These free sources publish one figure per
  release: there is no list of contributors, and no paid consensus feed is used.
- **Surprise** = actual − survey, only when both are in the same unit. **Standardised surprise** = surprise ÷ the
  sample standard deviation of the indicator's earlier surprises (at least 8); later data are never used.
- **Revised** is what the following release of the same indicator says this one was: its revised prior when the
  calendar or SURP has one, else its prior. Equal to the actual means not revised. It is empty for the latest
  release, and when the next recorded release is more than 1.6 typical intervals away (a release the worker did not
  see).
- **History** starts when SURP started recording on this computer, plus what the **Backfill Focus** and **Backfill
  TradingView** buttons of SURP imported. An indicator SURP has not recorded is answered from the calendar window
  (about 60 days back and 120 ahead), without a standardised surprise.
- **Times**: `eco_release_time` is UTC; `eco_release_local` uses the time zone of this computer. A source that
  publishes no release time leaves both empty.
- `asof` picks the latest release on or before a date: `pq.data.eco_surprise(asof='2026-06-30')`.
- **United States**: the official schedule (`ECO:US:CPI`, `ECO:US:PAYROLL`, `ECO:US:GDP`…) comes from FRED and needs the
  free FRED key in SOURCES. Without it those ids answer with that reason; the market-calendar ids
  (`ECO:US:TV:…`, listed by `pq.univ.eco('US')`) work without a key.
- Each indicator is one call to the worker. Use a minimum relevance to narrow a country universe (`eco('US', relevance=4)`).

The whole calendar of a country or region as one table is the worker's `ECO_CALENDAR` (see `excel/README.md`):
`pbb.get("/api/xl/bds", sec="ECO:US", fld="ECO_CALENDAR", fmt="json", end="+30D")`.

### Economics datasets

Use the single request ID `"ECO"` for datasets that take their country, indicator or series in the item arguments.
Each item returns the economics route's full JSON response, including source and freshness fields when available.
For route parameters named `from` and `to`, use `start` and `end` in PQL. Pass dates in the format the dataset accepts.

```python
import pql

pq = pql.Service()
d = pq.data
results = pq.execute(pql.Request("ECO", {
    "ipca": d.eco_wma(ds="BR.IPCA", tr="yoy", start="2025-01-01"),
    "forecast": d.eco_ecfc(country="BR", freq="A"),
    "calendar": d.eco_events(region="GLOBAL", countries="G7", feeds="all", relevance=4),
}))
ipca = results["ipca"].rows()[0]["ipca"]
if ipca["status"] == "ok":
    print(ipca["periods"], ipca["total"]["values"])
```

| Function | PQL items | Route reference |
|---|---|---|
| WMA | `eco_wma`, `eco_wma_datasets` | [Contributions](econ-wma.md) |
| ECFC | `eco_ecfc`, `eco_ecfc_countries`, `eco_ecfc_history` | [Forecasts](econ-ecfc.md) |
| ECTR | `eco_trade_meta`, `eco_trade_va`, `eco_trade_vasectors`, `eco_trade_latest`, `eco_trade_history`, `eco_trade_concentration` | [Trade](econ-ectr.md) |
| CAL | `eco_events`, `eco_calendar_regions`, `eco_calendar_presets`, `eco_calendar_event` | [Calendar](econ-eco.md) |
| ECST | `eco_wes_countries`, `eco_wes_tree`, `eco_wes_table`, `eco_wes_search`, `eco_wes_series` | [World economic statistics](econ-wes.md) |
| FEDS and BECO | `eco_fedsent`, `eco_fedsent_doc`, `eco_fedsent_lexicon`, `eco_beco` | [Fed sentiment and economics dashboard](econ-feds.md) |

Use `pql.describe("eco_wma")` to see item parameters. Some routes, including WMA and ECTR, return
`status="loading"` while a dataset is built. Repeat the query when the indicated retry interval elapses.
FEDS and BECO use cached scores. To populate them, run the backfill in the terminal.

### Series metadata

For macro series ids (`pq.univ.series([...])`): `SGS:`, `FRED:`, `IPEA:`, `IMF:`, `PTAX:`, `ECB:`, and the other
providers SERIES reads (`DBN:`, `WB:`, `ESTAT:`, `OECD:`, `BIS:`, `BLS:`…). The values are `px_last`.

```python
m = pq.data
pql.combined_df(pq.execute(pql.Request(pq.univ.series(["SGS:433", "FRED:CPIAUCSL", "IPEA:BM12_TJOVER12"]), [
    m.series_title(), m.series_source(), m.series_unit(), m.series_frequency(), m.series_seasonal_adj(),
    m.series_last_date(), m.series_last_update(), m.series_next_release()])))
```

| Item | Kind | Parameters | Unit | What |
|---|---|---|---|---|
| `series_title` | point | — | text | Title of the series. |
| `series_source` | point | — | text | Source of the series. |
| `series_unit` | point | — | text | Unit of the series. |
| `series_frequency` | point | — | D, W, M, Q, S or A | Frequency: D daily, W weekly, M monthly, Q quarterly, S semiannual, A annual. The source's own; when it gives none, inferred from the gap between the last observations. |
| `series_seasonal_adj` | point | — | SA, NSA, SAAR | Seasonal adjustment: SA, NSA or SAAR. FRED series: from FRED's record (needs the free key). Others: what the series name says; empty when the source does not say. |
| `series_last_date` | point | — | ISO date | Date of the last observation. |
| `series_last_update` | point | — | ISO date | Last update stated by the source: FRED (with the free key), Ipeadata and DBnomics. Empty for sources that do not publish it (BCB SGS, PTAX, IMF). |
| `series_fetched_at` | point | — | UTC date-time | When PersonalBB last read the series from its source (UTC). |
| `series_next_release` | point | — | ISO date | Date of the next release: series tied to a calendar event (SGS:433 → IPCA, FRED:PAYEMS → payrolls, SGS:432 → Copom…) and any FRED series with the free key. Empty for the others. |

An empty value means the source does not publish that fact; pql does not guess it. The one inferred field is
`series_frequency`, and only when the source gives no frequency.

### Reserved: datasets of the economics analyzers

The category id `econ_data` and the item prefixes `contrib_`, `fcst_`, `tiva_` and `umich_` are reserved for the
datasets the ECON analyzers serve under `/api/econ/…` (contributions to growth and inflation, forecasts by country,
indicator, year and contributor, OECD TiVA, the Michigan survey tables). They enter the catalogue when those routes
land on `main`; until then read them with the `pbb` client.

### Curves

| Item | Kind | Parameters | Unit | What |
|---|---|---|---|---|
| `di1_rate` | point | — | % per year (252 business days) | DI1 rate of each point of today's DI1 curve (universe pq.univ.curve('DI1')). |
| `di1_chg_bp` | point | — | basis points | DI1 change (bp) of each point of today's DI1 curve (universe pq.univ.curve('DI1')). |
| `di1_forward` | point | — | % per year | DI1 forward rate of each point of today's DI1 curve (universe pq.univ.curve('DI1')). |
| `di1_years` | point | — | years | Tenor (years) of each point of today's DI1 curve (universe pq.univ.curve('DI1')). |
| `di1_du` | point | — | business days | Business days of each point of today's DI1 curve (universe pq.univ.curve('DI1')). |
| `di1_expiry` | point | — | ISO date | Expiry of each point of today's DI1 curve (universe pq.univ.curve('DI1')). |
| `td_di_rate` | point | — | % per year | DI1 rate interpolated at the bond's tenor. Today, per Tesouro Direto bond. |
| `td_breakeven` | point | — | % per year | Breakeven inflation between nominal and IPCA+ rates at the bond's tenor (IPCA+ bonds). Today, per Tesouro Direto bond. |
| `td_spread_bp` | point | — | basis points | Bond rate minus interpolated DI (nominal bonds). Today, per Tesouro Direto bond. |
| `td_years` | point | — | years | Time to maturity in years (business days / 252). Today, per Tesouro Direto bond. |

### Tesouro Direto

| Item | Kind | Parameters | Unit | What |
|---|---|---|---|---|
| `td_buy_rate` | point + history | `dates`, `fill`, `per` | % per year (IPCA+/Selic: spread over the indexer) | Buy rate of the Tesouro Direto bond (id = symbol, e.g. tesouro-prefixado-01012029). With dates, the published daily history. |
| `td_sell_rate` | point + history | `dates`, `fill`, `per` | % per year | Sell rate of the Tesouro Direto bond (id = symbol, e.g. tesouro-prefixado-01012029). With dates, the published daily history. |
| `td_buy_price` | point + history | `dates`, `fill`, `per` | BRL per bond | Buy price of the Tesouro Direto bond (id = symbol, e.g. tesouro-prefixado-01012029). With dates, the published daily history. |
| `td_sell_price` | point + history | `dates`, `fill`, `per` | BRL per bond | Sell price of the Tesouro Direto bond (id = symbol, e.g. tesouro-prefixado-01012029). With dates, the published daily history. |
| `td_maturity` | point | — | ISO date | Maturity of the Tesouro Direto bond (id = symbol, e.g. tesouro-prefixado-01012029). |
| `td_kind` | point | — | LTN, NTN-F, LFT, NTN-B, NTN-B-P… | Type of the Tesouro Direto bond (id = symbol, e.g. tesouro-prefixado-01012029). |
| `td_name` | point | — | text | Name of the Tesouro Direto bond (id = symbol, e.g. tesouro-prefixado-01012029). |
| `td_indexer` | point | — | prefixado, ipca, selic, igpm | Indexer of the Tesouro Direto bond (id = symbol, e.g. tesouro-prefixado-01012029). |

### Debentures

| Item | Kind | Parameters | Unit | What |
|---|---|---|---|---|
| `deb_rate` | point + history | `dates`, `fill`, `per` | % per year | Average secondary-market indicative rate published by ANBIMA (% p.a.; for DI+ and IPCA+ it is the spread / real rate). With dates, the history: ANBIMA keeps only the last 5 business days online; every day read is stored by the worker, so the history grows while DEB is used. |
| `deb_pu` | point + history | `dates`, `fill`, `per` | BRL | Indicative unit price of the day (ANBIMA). With dates, the history: ANBIMA keeps only the last 5 business days online; every day read is stored by the worker, so the history grows while DEB is used. |
| `deb_pct_par` | point + history | `dates`, `fill`, `per` | percent | Indicative price as % of par (ANBIMA). With dates, the history: ANBIMA keeps only the last 5 business days online; every day read is stored by the worker, so the history grows while DEB is used. |
| `deb_duration` | point + history | `dates`, `fill`, `per` | business days | Duration in business days (ANBIMA). With dates, the history: ANBIMA keeps only the last 5 business days online; every day read is stored by the worker, so the history grows while DEB is used. |
| `deb_ntnb_ref` | point + history | `dates`, `fill`, `per` | text | NTN-B ANBIMA uses as the reference for the bond (IPCA+ debentures); with `pql.bonds.ntnb_symbols` it gives the spread over the government bond. |
| `deb_anbima_label` | point + history | `dates`, `fill`, `per` | text (e.g. IPCA + 6,50%) | ANBIMA's coupon label of the day; `pql.bonds.indexer` reads it as ipca / di_spread / di_pct / pre / igpm. |
| `deb_trade_price` | series | `dates`, `fill`, `per` | BRL | Average traded price per day in B3's OTC trade records (up to ~540 days). |
| `deb_trade_close` | series | `dates`, `fill`, `per` | BRL | Closing traded price per day in B3's OTC trade records (up to ~540 days). |
| `deb_trade_volume` | series | `dates`, `fill`, `per` | BRL | Traded volume per day in B3's OTC trade records (up to ~540 days). |
| `deb_trade_count` | series | `dates`, `fill`, `per` | count | Number of trades per day in B3's OTC trade records (up to ~540 days). |
| `deb_issuer` | point | — | text | Issuer from the issue's terms. |
| `deb_maturity` | point | — | ISO date | Maturity from the issue's terms. |
| `deb_indexer` | point | — | text (e.g. IPCA + 6,5%) | Coupon terms from the issue's terms. |
| `deb_index` | point | — | DI, IPCA, PRÉ… | Index from the issue's terms. |
| `deb_coupon` | point | — | % per year | Issue rate / spread from the issue's terms. |
| `deb_outstanding` | point | — | BRL | Amount outstanding from the issue's terms. |
| `deb_incentivized` | point | — | boolean | Incentivised (Law 12,431) from the issue's terms. |

### Funds (CVM)

| Item | Kind | Parameters | Unit | What |
|---|---|---|---|---|
| `fund_name` | point | — | text | Fund name in CVM's registry. |
| `fund_aum` | series | `dates`, `fill` | BRL | Net assets per month (date = last day of the month), for the months of the daily report the worker has loaded. |
| `fund_return` | series | `dates`, `fill` | fraction (0.01 = 1%) | Monthly quota return per month (date = last day of the month), for the months of the daily report the worker has loaded. |
| `fund_net_flow` | series | `dates`, `fill` | BRL | Net flow per month (date = last day of the month), for the months of the daily report the worker has loaded. |
| `fund_holders` | series | `dates`, `fill` | count | Holders per month (date = last day of the month), for the months of the daily report the worker has loaded. |

### Not covered

- **Watch lists**: the worker does not serve the terminal's W lists (they live in the interface), so there is no
  watch-list universe. Use `pq.univ.list([...])` or `pq.univ.portfolio()`.
- **Your own estimates** (the ESTIMATES routes): they are personal notes, not market data, and are left out.
- **US fundamentals** (`pe_ratio`, `roe`… on `AAPL.US`) need the SEC user agent set in SOURCES; without it the worker
  answers "CIK not found" and the item reports that error.
- **brapi Pro items** (`ev`, `ev_ebitda`, `ev_revenue`, `roic`, `ebitda_margin`, `net_debt_ebitda`, `target_price`,
  `target_upside`, `analyst_count`, `recommendation`) need a brapi key; without one each security gets the worker's
  error.
- **FII monthly reports, fund holdings, options, futures (other than the DI1 curve), US yield curves as a table**: not
  in the catalogue. FRED yields are available as series ids (`FRED:DGS10`). Any route can still be read with the
  `pbb` client (`notebooks/pbb.py`).
- **Debenture yield history** comes from ANBIMA's daily files, of which only the last 5 business days are online; the
  worker stores every day it reads, so the history grows while DEB (or pql) is used. For long rate histories use
  Tesouro Direto (`td_buy_rate(dates=...)`).

## Functions

Functions take expressions and are computed with pandas after the data arrive. They are lazy, like the items:
`pq.func.zscore(pq.data.pe_ratio())` fetches nothing until `pq.execute`.

Arithmetic works between items and numbers: `+ - * / **` and unary `-`. Comparisons `> >= < <= == !=` give
true/false (empty when a side is empty). Combine conditions with `&` (and), `|` (or), `~` (not); in a query string
`and`, `or`, `not` work too. Python's `and`/`or` do not work on pql expressions (they raise `TypeError`). Division by
zero gives an empty value.

How shapes combine:

- point with point: aligned by ID;
- series with series: aligned by ID and DATE (outer join);
- series with point: the point value is repeated on every date of its ID.

| Function | Gives | What |
|---|---|---|
| `range(start, end)` | date range | For `dates=`. |
| `avg(x)`, `median(x)`, `std(x)`, `min(x)`, `max(x)`, `sum(x)`, `count(x)` | point | On a series: one value per ID over its window. On a point item: one value across the universe, with ID `(all)`. `std` is the sample standard deviation. |
| `first(x)`, `last(x)` | point | First / last non-empty value of each ID (series only). |
| `pct_chg(x)` | point | `(last ÷ first − 1) × 100` per ID (series only). |
| `net_chg(x)` | point | `last − first` per ID (series only). |
| `diff(x, n=1)` | series | Value minus the value `n` observations earlier, per ID. |
| `pct_diff(x, n=1)` | series | `(value ÷ value n observations earlier − 1) × 100`, per ID. |
| `shift(x, n=1)` | series | The value `n` observations earlier, per ID. |
| `rolling(x, window=20, stat='mean', min_periods=window)` | series | Rolling `mean`, `std`, `zscore`, `sum`, `min`, `max` or `median` over the last `window` observations of each ID. |
| `zscore(x)` | same as x | Series: `(value − mean) ÷ std` over each ID's window. Point: across the universe. |
| `rank(x, ascending=true)` | same as x | Rank across IDs, ties get the lowest rank; 1 = smallest (largest with `ascending=false`). Series: on each date. |
| `cut(x, n=5)` | same as x | Quantile group 1…n across IDs (1 = lowest values). Series: on each date. |
| `group(x, by, stat='mean')` | same as x | Every ID gets its group's `mean`, `median`, `sum`, `count`, `min`, `max` or `std`; `by` is a point item such as `sector()` or `b3_sector()`. Series: per group and date. |
| `groupavg(x, by)`, `groupmedian`, `groupsum`, `groupcount` | same as x | Shortcuts for `group`. |
| `dropna(x)` | same as x | Drops empty values. |
| `abs(x)`, `log(x)` | same as x | Absolute value; natural log (empty for values ≤ 0). |

```python
px = pq.data.px_last(dates=pq.func.range("-1y", "0d"))
items = {
    "1y %": pq.func.pct_chg(px),
    "vol": pq.func.std(pq.func.pct_diff(px)),
    "z60": pq.func.rolling(px, 60, "zscore"),
    "P/E vs sector": pq.data.pe_ratio() / pq.func.groupmedian(pq.data.pe_ratio(), pq.data.b3_sector()),
    "P/B quintile": pq.func.cut(pq.data.pb_ratio(), 5),
}
pq.execute(pql.Request(pq.univ.members("IBOV"), items))
```

## Results

`pq.execute` returns a `Response`: a list of `ItemResult` in request order, also indexable by label
(`res["P/E"]`).

| Attribute | |
|---|---|
| `res.ids` | The resolved universe. |
| `res.df()` / `pql.combined_df(res)` | Only point items: one row per ID, one column per item. With series: one row per ID and DATE found in any series (outer join), point values repeated on each date of their ID; an ID with no series row keeps one row with an empty DATE. Index ID, DATE a column. |
| `res.errors` | `{label: {ID: message}}` for the items that failed somewhere. |
| `res.meta` | The universe's metadata (route, B3 date, source, `filtered_out`…), the request text and the id count. |
| `item.kind` | `point` or `series`. |
| `item.rows()` | A list of plain dicts `{ID, [DATE], <label>, extra columns}`. Works without pandas. |
| `item.df()` | pandas DataFrame indexed by ID; for a series, `DATE` (datetime64) is a column. `df.attrs` holds the simple `meta` values and the errors. |
| `item.errors` | `{ID: message}`: the worker's own message for each security that failed. |
| `item.meta` | `item`, `params`, `kind`, `routes`; `source`, `ingested_at`, `stale`, `date`, `basis`… when the worker reported them; `provider` (the catalogue's description of the source); `currency` and `fx` after a conversion. For a calculation: `expression` and the `items` metas. |

A point data item has a row for every ID of the universe, empty when that security failed. Calculations keep the rows
pandas produces (a failed ID may be missing).

`dividends` rows carry extra columns: `type`, `pay_date`, `cum_date`.

## Query strings

```
get(<items>) for(<universe>) [with(<name>=<value>, …)]
```

The three clauses can come in any order; `get` and `for` are required.

```
get(px_last, 'P/E'=pe_ratio, chg=pct_chg(px_last(dates=range(-1y, 0d))))
for(filter(members('IBOV'), market_cap > 1e10 and pe_ratio < 15))
with(currency=USD)
```

Grammar:

```
query    := clause clause [clause]            -- get(...) for(...) [with(...)], any order
get      := 'get' '(' item (',' item)* ')'      item := [label '='] expr ; label := NAME | STRING
for      := 'for' '(' universe ')'
with     := 'with' '(' [NAME '=' value (',' NAME '=' value)*] ')'
universe := STRING | '[' values ']' | NAME '(' args ')'
            -- members, list, series, tesouro, debentures, curve, funds, portfolio,
            -- filter(universe, condition), union(a, b), intersect(a, b), difference(a, b)
expr     := or ; or := and (('or' | '|') and)* ; and := not (('and' | '&') not)*
not      := ('not' | '~') not | cmp ; cmp := sum [('>' | '>=' | '<' | '<=' | '==' | '!=') sum]
sum      := prod (('+' | '-') prod)* ; prod := unary (('*' | '/') unary)*
unary    := '-' unary | power ; power := atom [('^' | '**') unary]
atom     := NUMBER | STRING | DATE | RELDATE | '[' values ']' | '(' expr ')'
          | NAME [ '(' [arg (',' arg)*] ')' ] ; arg := [NAME '='] value
```

- Numbers: `12`, `0.5`, `.5`, `1e10`. Strings: `'…'` or `"…"`, with `\` escaping the next character.
- Dates: ISO `2024-01-31`; relative `-90d`, `-2w`, `-6m`, `-1y`, `0d` (an integer followed by d, w, m or y).
- `true`, `false`, `null`.
- A bare name is a data item. As an argument value (`fill=prev`, `members(IBOV)`, `rolling(x, 20, zscore)`) a name
  that is not a data item is a word, the same as a quoted string.
- Item parameters are named only: `px_last(dates=range(-1y, 0d))`; `dates=-1y` means `range(-1y, 0d)`.
- Comparisons do not chain (`1 < x < 3` is an error: write `(x > 1) & (x < 3)`).
- Constant arithmetic is folded while parsing (`2 * 3` becomes `6`; `1/0` is an error).

Errors in a query string raise `pql.QueryError` with the 0-based position of the problem, the line and a caret:

```
pql.errors.QueryError: unknown name 'px_lst' (did you mean px_last, px_low, px_date?) (position 4)
  get(px_lst) for('A')
      ^
```

The parser is a hand-written tokenizer and recursive-descent parser; it never calls `eval` or `exec`.

## Errors

| Exception | When |
|---|---|
| `pql.WorkerNotRunning` | Nothing listens at the worker address. It stops the whole request. |
| `pql.PQLError` | The worker answered with an error (`.status`, `.path`, `.payload` with the worker's JSON), a timeout or another network failure. Raised directly only when the universe cannot be resolved; for data items it is caught per security and recorded in `item.errors`. |
| `pql.QueryError` | A bad query string or Request: unknown item, function or parameter, invalid value, `dates=` on an item without history, a series where a point is needed. Subclass of `PQLError` and `ValueError`; `.pos` is the position in the query string (or `None`). |
| `pql.PandasMissing` | `.df()`, `combined_df`, a function or a filter without pandas installed. Subclass of `ImportError`. `.rows()` keeps working. |

Partial failures never abort a request: a security that fails (unknown ticker, no data in the window, an item that
does not apply to it, a provider error) gets an entry in that item's `errors` and the other securities are returned.

## Lists, interactive widgets and relative value

Notebooks and published apps can use more than items:

- `pql.lists` reads lists of ids (pasted, or dragged from the terminal).
- `pql.ui` holds the widgets: `ListField`, `Grid`, `Matrix` and `PlotPane`, plus `link` (outputs that follow a selection).
- `pql.relval` computes z-scores, std bands, days outside a band, a weighted z and cap-weighted sector multiples.
- `pql.bonds` builds bond lists and computes indexers, NTN-B spreads, pair matrices and coverage.

All four are documented in [pbquant-lists.md](pbquant-lists.md).

## How requests reach the worker

- Items served by the worker's `/api/xl/bdp` are fetched with **one call per security** for all such items that share
  the same query parameters (at most 12 fields per call); `/api/xl/bdh` histories likewise, per security and window.
- Tables (`/api/members/<index>`, `/api/tesouro`, the DI1 and Tesouro curves) are read **once** for the whole
  universe.
- Per-security routes (`/api/security`, `/api/tesouro/history`, `/api/deb`, `/api/fflow/fund`, dividends) are called
  once per security; identical calls in one request are made once.
- Distinct calls run on a thread pool of `max_workers` (default 8) with the `timeout` of the Service.

## Limits

- Data are the worker's: prices are delayed as the sources deliver them; nothing is real time.
- Universes are resolved when the request runs (today's index members); there is no point-in-time membership.
- `pct_chg`, `diff`, `rolling`… count **observations**, not calendar days.
- `per` for non-price items keeps the last observation of each period; it does not average.
- Currency conversion covers BRL, USD and EUR only, by PTAX.
- `(all)` is the ID of a cross-sectional reduction (`avg(pe_ratio)`).
- The library needs Python 3.12 or newer. It imports only the standard library at import time; pandas is imported
  when a DataFrame or a calculation is needed.
