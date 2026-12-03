# PersonalBB in Excel (BDP / BDH / BDS-style formulas)

Pull PersonalBB data into Excel for Windows with formulas, straight from the local worker on
`http://127.0.0.1:18100`. Nothing here needs admin rights, and nothing changes Excel, Trust Center or
registry settings. The worker only listens on loopback, so these formulas only work on the computer that runs
PersonalBB, and only while the worker is running.

In the terminal, `PETR4 XL` builds every formula below for you, with copy buttons and a live preview.

## The worker routes

| Route | Returns |
|---|---|
| `/api/xl/bdp?sec=PETR4&fld=PX_LAST` | One value as plain text, e.g. `52.91`. With several fields (`fld=PX_LAST,COMP_PE,DY_12M`) it returns one tab-separated row. |
| `/api/xl/bdh?sec=PETR4&fld=PX_LAST&start=2024-01-01&end=2024-12-31&per=W` | History: a `date` column plus one column per field (up to 12). |
| `/api/xl/bds?sec=PETR4&fld=DVD_HIST` | A bulk table. |
| `/api/xl/flds?q=dividend` | The supported fields. The terminal's `FLDS` lists every field the app has; this list is the subset Excel can pull. |
| `/api/xl/addin.bas` | `PersonalBB.bas`, with the port already set to the worker that served it. |

Common parameters:

- **Output.** `fmt=tsv` (the default), `csv` or `json`. `hdr=0|1` controls the header row (BDH and BDS default to 1, BDP to 0).
- **Numbers.** By default numbers use a dot decimal with no thousands separator and no exponent, and dates are ISO (`2024-01-31`). With `dec=,` numbers use a comma decimal, and CSV switches to `;` as its delimiter.
- **History options.** `per=D|W|M|Q|Y`. Each period keeps its last observation: open = first, high = max, low = min, volume = sum. `points=N` keeps only the last N rows.
- **Dates** (`start`/`end`) accept ISO dates, `20240101`, an Excel date serial such as `45292` (what `"&start="&A1` produces when A1 holds a date), `-30D`, `-2W`, `-6M`, `-1Y`, `YTD` or `TODAY`. The default window is the last year.
- **Overrides.** `period=1M…10Y|YTD|MAX` sets the window of the return fields (default `1Y`). `ref=2027` and `base=0|1` apply to Focus. `doc=DFP|ITR` selects annual or quarterly filings for `RAT_*`.
- **Errors.** In text mode an error comes back as HTTP 200 with the body `#N/A <reason>`, e.g. `#N/A campo desconhecido: XYZ`, so the cell shows why. `WEBSERVICE` would show `#VALUE!` for any non-200 status. With `fmt=json`, errors use the normal 400/502 JSON.

### Securities (`sec`)

| Kind | Examples |
|---|---|
| B3 | `PETR4`, `BOVA11`. Bloomberg style also works: `PETR4 BZ Equity` |
| US | `AAPL.US`, or `AAPL US` / `AAPL US Equity` |
| Crypto | `BTC-USD.CRYPTO` or `BTC-USD` |
| brapi indices | `^BVSP` |
| Macro series (the ids `SERIES` takes) | `SGS:432`, `SGS:433`, `FRED:DGS10`, `IPEA:…`, `IMF:…`, `PTAX:USD`, `ECB:USD`, `DBN:…`, `WB:…` and the other `SERIES` providers |
| Economic indicators (CAL / SURP) | `ECO:BR:IPCA`, `ECO:US:CPI`, `ECO:US:PAYROLL`, `ECO:BR:COPOM`, `ECO:US:TV:<TITLE>`; for the calendar tables a country or region: `ECO:BR`, `ECO:US`, `ECO:ALL`, `ECO:GLOBAL`, `ECO:EU`, `ECO:JP` |
| Focus expectations | `FOCUS:IPCA`, `FOCUS:SELIC`, `FOCUS:CAMBIO`… with `ref=<year>` |
| Index for `INDX_MEMBERS` | `IBOV`, `IBXX`, `SMLL`, `IDIV`, `IFIX`… |

### Fields (`fld`)

The ids reuse the terminal's FLDS catalogue where one exists. Bloomberg mnemonics with the same meaning and unit
are accepted as aliases: `LAST` → `PX_LAST`, `PE_RATIO` → `COMP_PE`, `PX_TO_BOOK_RATIO` → `COMP_PVP`,
`CUR_MKT_CAP` → `COMP_MARKET_CAP`, `DVD_HIST_ALL` → `DVD_HIST`, `INDX_MWEIGHT` → `INDX_MEMBERS`. Full list:
`/api/xl/flds`.

- **BDP and BDH.**
  - Prices: `PX_LAST` (also the last value of a macro series and the Focus median), `PX_OPEN`, `PX_HIGH`, `PX_LOW`, `PX_VOLUME`, `PX_ADJ`.
  - Focus: `FOCUS_MEAN`, `FOCUS_SD`, `FOCUS_MIN`, `FOCUS_MAX`, `FOCUS_RESP`.
  - Economic releases (`ECO:` ids; BDH gives one row per release): `ECO_SURVEY`, `ECO_ACTUAL`, `ECO_PRIOR`, `ECO_REVISED`, `ECO_SURPRISE`, `ECO_SURPRISE_Z`.
- **BDP only.**
  - Economic releases (`ECO:` ids, the latest release with a value; `asof=` caps its date): `ECO_NAME` (`lang=en` for English), `ECO_COUNTRY`, `ECO_RELEASE_DT`, `ECO_RELEASE_TIME` (UTC), `ECO_RELEASE_LOCAL` (this computer's time zone), `ECO_PERIOD`, `ECO_SURVEY_SOURCE`, `ECO_RELEVANCE` (1 to 4 bars), `ECO_UNIT`; the next scheduled release: `ECO_NEXT_DT`, `ECO_NEXT_TIME`, `ECO_NEXT_LOCAL`, `ECO_NEXT_PERIOD`, `ECO_NEXT_SURVEY`.
  - Series metadata (macro series ids): `NAME` (alias `SERIES_TITLE`), `SERIES_SOURCE`, `UNIT`, `SERIES_FREQ` (D W M Q S A), `SERIES_SA` (SA / NSA / SAAR), `PX_DATE` (alias `SERIES_LAST_DT`), `SERIES_LAST_UPDATE`, `SERIES_FETCHED_AT`, `SERIES_NEXT_RELEASE`.
  - Snapshot: `PX_DATE`, `CHG_NET_1D`, `CHG_PCT_1D` (percentage points), `HIGH_52WEEK`, `LOW_52WEEK`, `NAME`, `CRNCY`, `UNIT`.
  - Returns, as fractions over `period`: `TOT_RETURN`, `PX_RETURN`, `DVD_CONTRIB`, `TOT_RETURN_ANN`, `VOLATILITY`, `MAX_DRAWDOWN`, and `DY_12M`.
  - Multiples: 18 `COMP_*` fields (`COMP_PE`, `COMP_PVP`, `COMP_EV_EBITDA`, `COMP_DY`, `COMP_ROE`, `COMP_ROIC`, margins, `COMP_NET_DEBT_EBITDA`, third-party targets…). These are B3 stocks only and need brapi Pro.
  - Ratios: 15 `RAT_*` fields from the filed statements (B3 via CVM, US via SEC). Each value is the latest period that has one. Money is in currency units.
- **BDH only.** `TOT_RETURN_INDEX`: distributions reinvested, 100 on the first day of the window.
- **BDS.**
  - `DVD_HIST`: cum date, ex date, payment, approval, amount, type; newest first.
  - `INDX_MEMBERS`: ticker, name, weight as a fraction, theoretical quantity, sector.
  - `FOCUS_TABLE`: one row per indicator and year: median now, 1 and 4 weeks earlier, trend, mean, sd, min, max, respondents, 5-day median.
  - `FOCUS_COPOM`: Selic per Copom meeting.
  - `DI1_CURVE`: rate % p.a., Δ bp, forward.
  - `TD_CURVE`: Tesouro Direto rates, DI, breakeven.
  - `RAT_TABLE`: ratios × periods.
  - `ECO_RELEASES` (sec = an indicator): one row per release, oldest first: date, UTC time, local time, period, survey, actual, prior, revised, surprise, standardised surprise, unit, survey source, relevance. `start` / `end` cut the window.
  - `ECO_CALENDAR` (sec = a country or region): the economic calendar from 3 days back to 21 days ahead (`start`, `end`, which also takes `+30D`; at most 200 days): date, times, country, indicator id, event, period, relevance, survey, actual, prior, surprise, standardised surprise, unit, kind, source. `relevance=4` keeps four-bar releases. `all=1` adds minutes, surveys and holidays.
  - `ECO_INDICATORS` (sec = a country or region): the indicator ids with name, relevance, the series behind them and how many releases are recorded.
  - Economics datasets (sec = `ECO`) use dedicated fields such as `ECO_WMA`, `ECO_ECFC` and `ECO_WES_TABLE`. Use `view=` to pick a table when a dataset exposes several.

#### Economic releases and surprises: what the numbers are

- **Survey** is the consensus the terminal's `SURP` compares each release with: the Focus median for Brazilian
  indicators it covers, otherwise the forecast of the market calendars (TradingView, then ForexFactory). `SURP`
  photographs it before the release time, so the value does not move afterwards. These free sources publish one
  figure per release; there is no list of contributors.
- **Surprise** = actual − survey, only when both are in the same unit. **Standardised surprise** = surprise ÷ the
  sample standard deviation of the indicator's earlier surprises (at least 8 of them); it never uses later data.
- **Revised** is what the following release of the same indicator says this one was (its revised prior when the
  calendar has one, else its prior). Equal to the actual means no revision; the latest release has none yet.
- History starts when `SURP` started recording on this computer (plus what the **Backfill Focus** and **Backfill TradingView** buttons of `SURP` imported). An
  indicator `SURP` has not recorded is answered from the calendar window (about 60 days back, 120 ahead), without a
  standardised surprise.
- Local time is the time zone of this computer. Sources that publish no release time leave the time cells empty.
- The official US schedule (`ECO:US:CPI`, `ECO:US:PAYROLL`…) comes from FRED and needs the free FRED key in
  `SOURCES`. Without it use the market-calendar ids (`ECO:US:TV:…`), which `=PBECOLIST("US")` lists.

#### Series metadata: where each field comes from

| Field | Source |
|---|---|
| `NAME`, `UNIT`, `SERIES_SOURCE` | The series as `SERIES` shows it. |
| `SERIES_FREQ` | The source's own frequency; when it gives none, inferred from the gap between the last observations. |
| `SERIES_SA` | FRED's series record (needs the free FRED key in `SOURCES`); for the other sources, what the series name says. Empty when the source does not say. |
| `PX_DATE` | Date of the last observation. |
| `SERIES_LAST_UPDATE` | FRED (with the key), Ipeadata and DBnomics state it. BCB SGS, PTAX and the IMF do not: the cell is empty, and `SERIES_FETCHED_AT` tells when PersonalBB last read the source. |
| `SERIES_NEXT_RELEASE` | Series tied to a calendar event (`SGS:433` → IPCA, `SGS:432` → Copom, `FRED:PAYEMS` → payrolls…) and any FRED series with the key (FRED's release dates). Empty for the others. |

Units follow the terminal. Returns, yields, margins and weights are fractions (`0.05` = 5%; format the cell as
%). Rates on curves and Selic are in % p.a., as published.

## Way 1: built-in `WEBSERVICE` (no add-in, no macros)

`WEBSERVICE` exists in Excel 2013 and later, on Windows only. It returns text, so wrap it to get numbers. The
function names follow Excel's display language. The argument separator follows Windows' list separator: `,` in
English, `;` in pt-BR.

| | English Excel | pt-BR Excel |
|---|---|---|
| Number, any locale | `=NUMBERVALUE(WEBSERVICE("http://127.0.0.1:18100/api/xl/bdp?sec=PETR4&fld=PX_LAST"),".",",")` | `=VALORNUMÉRICO(SERVIÇOWEB("http://127.0.0.1:18100/api/xl/bdp?sec=PETR4&fld=PX_LAST");".";",")` |
| Number with the `dec=,` trick (comma-decimal locale) | `=VALUE(WEBSERVICE("…&fld=PX_LAST&dec=,"))` | `=VALOR(SERVIÇOWEB("http://127.0.0.1:18100/api/xl/bdp?sec=PETR4&fld=PX_LAST&dec=,"))` |
| Text | `=WEBSERVICE("…/bdp?sec=PETR4&fld=NAME")` | `=SERVIÇOWEB("…/bdp?sec=PETR4&fld=NAME")` |
| Security from a cell | `=NUMBERVALUE(WEBSERVICE("…/bdp?fld=PX_LAST&sec="&ENCODEURL(A2)),".",",")` | `=VALORNUMÉRICO(SERVIÇOWEB("…/bdp?fld=PX_LAST&sec="&CODIFURL(A2));".";",")` |

`NUMBERVALUE(text, ".", ",")` reads a dot-decimal number whatever the Windows locale, so it is the safe default.
`dec=,` makes the worker write `52,91`, which plain `VALUE` (or `--`) reads in a comma-decimal locale. Dates
(`PX_DATE`) also convert with `NUMBERVALUE`/`VALUE`; format the cell as a date.

**History and tables in Excel 365** spill with `TEXTSPLIT`:

```
=LET(t,TEXTSPLIT(WEBSERVICE("http://127.0.0.1:18100/api/xl/bdh?sec=PETR4&fld=PX_LAST,PX_VOLUME&start=-1Y&per=W"),CHAR(9),CHAR(10)),IF(t="","",IFERROR(NUMBERVALUE(t,".",","),t)))
=LET(t;DIVIDIRTEXTO(SERVIÇOWEB("http://127.0.0.1:18100/api/xl/bdh?sec=PETR4&fld=PX_LAST,PX_VOLUME&start=-1Y&per=W");CARACT(9);CARACT(10));SE(t="";"";SEERRO(VALORNUMÉRICO(t;".";",");t)))
```

`IF(t="","",…)` keeps missing values empty, because `NUMBERVALUE("")` is 0. With `dec=,` in a comma-decimal
locale, `IFERROR(--t,t)` does the same job. The date column comes back as date serials; format it as a date. Limits: a `WEBSERVICE` answer is at most
32,767 characters, which is about 1,500 daily rows of one field (use `per=W`/`M`, `points=` or Way 2/3 for more).
It recalculates on Ctrl+Alt+F9. It does not work in Excel for Mac or Excel for the web.

## Way 2: the VBA add-in (`PBDP`, `PBDH`, `PBDS`, `PBECO`, `PBSERIES`)

1. Get `PersonalBB.bas`: this folder, or download it from the worker
   (`http://127.0.0.1:18100/api/xl/addin.bas`, or the link in `XL`). The download already carries the worker's
   port. Otherwise edit `Public Const PBB_PORT As Long = 18100` at the top of the module.
2. In Excel: **Alt+F11** opens the VBA editor. Choose **File → Import File…** and pick `PersonalBB.bas`.
3. To have the functions in every workbook, save the workbook as an add-in. Choose **File → Save As** and the type
   **Excel Add-in (\*.xlam)**. Excel proposes `%APPDATA%\Microsoft\AddIns`; keep it. Then go to
   **File → Options → Add-ins → Manage: Excel Add-ins → Go…** and tick **PersonalBB**. (Or keep the module in one
   `.xlsm` workbook.)

```
=PBDP("PETR4","PX_LAST")                                 52.91
=PBDP("PETR4","PX_LAST,COMP_PE,DY_12M")                  one row, spills right
=PBDP("FOCUS:IPCA","PX_LAST","ref=2027")                 Focus median for 2027
=PBDP("PETR4","TOT_RETURN","period=YTD")                 fraction
=PBDH("PETR4","PX_LAST,PX_VOLUME",DATE(2024,1,1),"2024-12-31","W")
=PBDH("SGS:432","PX_LAST","-5Y",,"M",FALSE)              no header row
=PBDS("PETR4","DVD_HIST")
=PBDS("IBOV","INDX_MEMBERS")
=PBFLDS("dividend")                                      field list
=PBECO("BR:IPCA")                                        last IPCA print
=PBECO("US:CPI","SURVEY,ACTUAL,SURPRISE,SURPRISE_Z")     one row, spills right
=PBECO("BR:IPCA","NEXT_DT,NEXT_LOCAL,NEXT_SURVEY")       the next release
=PBECO("US:PAYROLL","SURPRISE",DATE(2026,6,30))          the latest release up to a date
=PBECOH("BR:IPCA","-2Y")                                 release history table
=PBECOCAL("US",,"+30D",4)                                US calendar, next 30 days, four-bar relevance
=PBECOLIST("BR")                                         indicator ids of a country
=PBECODATA("WMA","ds=BR.IPCA&tr=yoy")                     contributions by period and component
=PBECODATA("ECFC","country=BR","contributors")            forecast contributors
=PBECODATA("TRADE_HISTORY","reporter=BR&partner=US")       trade flow history
=PBECODATA("WES_TABLE","country=US&from=2025-01&to=2025-12")
=PBECODATA("FEDSENT","kind=statement","index")
=PBECODATA("EVENTS","region=GLOBAL&countries=G7&relevance=4")
=PBSERIES("SGS:433")                                     title, source, unit, frequency… with a header row
=PBSERIES("FRED:CPIAUCSL","SEASONAL_ADJ")                one field
```

Use `;` instead of `,` in pt-BR Excel. In Excel 365 the arrays spill. In Excel 2010–2019 select the output range
first and confirm with **Ctrl+Shift+Enter**.

The `PBECODATA(dataset, overrides, view, headers)` formula spills one table. The first view runs by default.
Find the field IDs and supported views with `=PBFLDS("WMA")`, or use the same field with
`=PBDS("ECO","ECO_WMA",TRUE,"ds=BR.IPCA&tr=yoy")`. The catalogue covers WMA, ECFC, ECTR, CAL, ECST, FEDS and BECO.
The [PQL reference](../docs/pql.md#economics-datasets) links to the route parameter definitions. Use `from` and
`to` for data windows when the route defines them. Structured cells, such as bilingual labels or contributor maps,
are JSON text in Excel.

If a dataset is still loading, run `PBRefresh` once it is ready. JSON BDS responses also include available source,
freshness and error metadata. For workbooks that used `relevance=3` to select the highest relevance, set it to `4`.

- **Arguments.** `start`/`end` accept Excel dates, numbers like `20240101`, or the text forms above. An empty `end` means today.
- **Types.** Dates come back as Excel dates, numbers as numbers (parsed with a dot decimal whatever the locale), everything else as text. Format date columns as dates.
- **HTTP and timeouts.** The module uses `MSXML2.ServerXMLHTTP.6.0`, falling back to `WinHttp.WinHttpRequest.5.1`, both late-bound so no references are needed. Timeouts are resolve 2 s, connect 3 s, send 10 s and receive 120 s; the first `RAT_*`/`COMP_*` call may download filings.
- **Errors.** They show as text: `#N/A PersonalBB worker unreachable at 127.0.0.1:18100 (…)`, `#N/A campo desconhecido: XYZ`, `#N/A sem dado`.
- **Cache.** Identical requests within 60 seconds are answered from memory. **Alt+F8 → PBRefresh** clears the cache and recalculates.
- **Macro security.** The module is plain VBA and declares no Windows API calls. Excel's macro settings apply as usual. If macros are blocked, use Way 1 or Way 3; this project never changes those settings for you.

## Way 3: Power Query (Data → From Web)

For long histories and refreshable tables, go to **Data → Get Data → From Other Sources → From Web**. Paste a CSV
URL, e.g.

```
http://127.0.0.1:18100/api/xl/bdh?sec=PETR4&fld=PX_LAST,PX_VOLUME&start=2015-01-01&per=D&fmt=csv
```

If asked how to connect, choose **Anonymous**. Or open **Data → Get Data → From Other Sources → Blank Query →
Advanced Editor** and paste:

```
let
    Fonte = Csv.Document(
        Web.Contents("http://127.0.0.1:18100/api/xl/bdh?sec=PETR4&fld=PX_LAST,PX_VOLUME&start=2015-01-01&per=D&fmt=csv"),
        [Delimiter = ",", Encoding = 65001, QuoteStyle = QuoteStyle.Csv]),
    Tabela = Table.PromoteHeaders(Fonte, [PromoteAllScalars = true]),
    Tipos = Table.TransformColumnTypes(Tabela,
        {{"date", type date}, {"PX_LAST", type number}, {"PX_VOLUME", type number}}, "en-US")
in
    Tipos
```

The `"en-US"` culture makes Power Query read the dot decimals and ISO dates whatever the Windows locale, so keep
`dec` at its default for Power Query. **Data → Refresh All** reloads the table. BDS tables work the same way:
`…/api/xl/bds?fld=FOCUS_TABLE&fmt=csv`.

## What is not supported (honestly)

- Bloomberg overrides beyond `period`, `ref`, `base` and `doc`, and any field not in `/api/xl/flds`.
- Real time / RTD. Every value is the worker's latest data. Quotes are as delayed as their source: brapi for B3,
  Tiingo/Finnhub for the US, exchange public data for crypto. Recalculate to refresh.
- Futures contracts, options and debentures as `sec`; use `FUT`, `OPT` and `DEB` in the terminal. Intraday bars.
- `COMP_*` needs a brapi Pro token and covers B3 stocks only. Without a brapi token, B3 price history is about 3
  months unless COTAHIST files were imported. `^BVSP` needs a brapi token.
- `WEBSERVICE` and the VBA add-in are Windows-only. Excel for the web cannot reach a worker on your computer.
- Requests are synchronous, so a sheet with hundreds of `PBDP` cells recalculates one call at a time. Prefer one
  `PBDP` with several fields, or a `PBDS`/`PBDH` table.
