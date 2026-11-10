# XSCR — cross-sectional screen on SEC XBRL frames (W5-2)

Code: `sidecar/src/personalbb_worker/sources/edgar_frames.py` (fetch + disk cache), `xbrlscreen.py` (screen logic, routes),
UI `apps/desktop/src/functions/xscr.ts` (+ `xscr.css`), tests `sidecar/tests/test_xbrlscreen.py` with hand-made fixtures in
`sidecar/tests/data_w5/` (the SEC frame JSON shape).

## Source

`https://data.sec.gov/api/xbrl/frames/{taxonomy}/{concept}/{unit}/{period}.json` returns, for one concept, unit and calendar
period, one fact per filer. Periods: `CY2024` (calendar-year duration, ~365 days), `CY2024Q3` (calendar-quarter duration,
~91 days), `CY2024Q3I` (an instant: balance-sheet concepts). Units: `USD`, `USD-per-shares` (the SEC spells `USD/shares`
that way in the URL), `shares`, `pure`. For each filer the SEC picks the fact that best fits the calendar period (within
about 30 days), so a company with a fiscal year ending in June or September appears under the calendar year it mostly
overlaps: every value in the output carries its real `end` date and its accession number `accn` (the UI links the filing
index). Requests use `net.get_json(..., source="SEC EDGAR")` with `edgar._headers()` (the user's `SEC_USER_AGENT`), so they
share the 0.11 s pacing (`net._throttle`), circuit breaker and stats of every other SEC call.

Cache: `config.DATA_DIR/sec_frames/<taxonomy>__<concept lower-case>__<unit>__<period>__<sha1 of the exact spelling>.json` (the hash keeps
`Revenues` and `revenues` apart on case-insensitive file systems; each file repeats taxonomy/concept/unit/period and a mismatch is a miss), rows in compact form
`[cik, val, end, accn, name]`; TTL 30 days when the period closed more than 120 days ago, else 1 day; a 404 ("no frame") is
cached for the same TTL; the folder is trimmed to 400 MiB, oldest first; `refresh=1` forces a download; any failed refresh
(403, network, a non-JSON body) serves the stale copy when there is one (marked `stale`); a missing `SEC_USER_AGENT` aborts the
screen with its own message.

## API

`GET /api/xscr?period=CY2024&where=revenue>1e10;net_margin>0.2&sort=roe&dir=desc&limit=100[&tickers=AAPL,MSFT][&show=a,b][&refresh=1]`

- `period` `CY2024` or `CY2024Q3` (2009 on). `where` up to 8 conditions `<metric><op><number>`, op in `> >= < <=`, joined by `;`.
  Units in the worker: money in raw dollars (10 billion = `1e10`), ratios and growth as decimals (20 % = `0.2`).
  The UI turns `10B`, `500M`, `20%` into those numbers; the worker does not.
- `sort` any metric (default: the first condition's), `dir` `desc` (default) or `asc`, `limit` 1-500 (default 100), `show` extra
  metric columns, `tickers` restricts the universe (max 500; unresolved tickers are listed).
- Result: `rows[]` = `{cik, ticker|null, name, metrics{key: {v, concept, end, accn, url, inputs?}|null}}`, `counts`
  (`universe`, `matched`, `returned`, `missing{metric: n}`), `frames[]` (each frame fetched: status `ok|none|error`, rows,
  cache `hit|miss|stale`), `notes`, `caveats`, `source`, `ingested_at`, `stale`.
- Errors: no frame (404) = empty, said in `frames`/`notes`; 403 = HTTP 502 `SourceError` with a pt+en message about
  `SEC_USER_AGENT`; a missing user agent is the existing `edgar._headers()` message; another network failure on one frame is
  recorded (`status: error`) and the screen continues; if every frame fails the call fails.

`GET /api/xscr/concepts` — the catalogue below, operators, units, the custom-concept syntax and the caveats.

## Metrics

Raw (flow metrics use the duration frame of the period, balance-sheet metrics the instant at its end: `CY2024` -> `CY2024Q4I`,
`CY2024Q3` -> `CY2024Q3I`). Several concepts are merged per company in the order shown: the first concept with a fact wins
and the row says which one.

| key | concepts (priority) | unit / kind |
|---|---|---|
| revenue | Revenues > RevenueFromContractWithCustomerExcludingAssessedTax > SalesRevenueNet | USD, duration |
| gross_profit | GrossProfit | USD, duration |
| operating_income | OperatingIncomeLoss | USD, duration |
| net_income | NetIncomeLoss > ProfitLoss (includes non-controlling interests) | USD, duration |
| total_assets / current_assets | Assets / AssetsCurrent | USD, instant |
| liabilities / current_liabilities | Liabilities / LiabilitiesCurrent | USD, instant |
| equity | StockholdersEquity > StockholdersEquityIncludingPortionAttributableToNoncontrollingInterest | USD, instant |
| cash | CashAndCashEquivalentsAtCarryingValue | USD, instant |
| long_term_debt | LongTermDebtNoncurrent only (`LongTermDebt` also holds the current portion, so it is not mixed in) | USD, instant |
| operating_cash_flow | NetCashProvidedByUsedInOperatingActivities | USD, duration |
| capex | PaymentsToAcquirePropertyPlantAndEquipment (a positive payment) | USD, duration |
| eps_diluted | EarningsPerShareDiluted | USD/shares, duration |

Derived (computed per company from the raw values of the same period; the row lists its inputs with their `end`/`accn`):

| key | formula |
|---|---|
| gross_margin, operating_margin, net_margin | gross_profit / operating_income / net_income divided by revenue |
| roe | net_income / equity at the period end (not the average; a quarter is not annualised) |
| roa | net_income / total_assets at the period end |
| debt_to_equity | long_term_debt (noncurrent only) / equity |
| current_ratio | current_assets / current_liabilities |
| fcf | operating_cash_flow − capex (capex as a positive payment) |
| revenue_growth, eps_growth | value / value one year earlier − 1 (`CY2024` vs `CY2023`, `CY2024Q3` vs `CY2023Q3`), joined by CIK, taken from the first concept in priority order present in BOTH years (a company that changed tags has no growth, it is counted as misaligned); the prior period must end 365 ± 45 days earlier and its value must be > 0 |

Custom concept: `gaap:<Concept>[:USD|USDps|shares|pure][:d|i]`, e.g. `gaap:Goodwill:USD:i` (name validated with
`^[A-Za-z][A-Za-z0-9]{1,150}$`, unit from a whitelist, `d` duration by default, `i` instant; at most 4 per query).

## Missing data

A missing fact never becomes zero. A company without a value for a metric is excluded from the conditions on it and counted in
`counts.missing[metric]` (no fact). Three other causes null a derived value and are counted apart, so they are not mistaken
for "no data":

- `counts.invalid[metric]`: the denominator is zero or negative (equity, assets, revenue, current liabilities), the growth base is
  zero or negative, or capex is negative (`fcf`); a loss over negative equity is not a "positive ROE".
- `counts.misaligned[metric]`: the end dates of the inputs differ by more than 45 days (a flow from a September fiscal year over
  the December instant), or growth has no concept present in both years / a prior period not about a year earlier.

`fcf` is also null without a capex fact. Sorting puts nulls last in both directions. The universe is the set of companies present
in at least one frame the query fetched (the SEC publishes no universe), so `missing` is only meaningful with two or more
metrics; with `tickers` it is the user's list (tickers are read from the stored SEC ticker table, no per-ticker request;
`BRK.B` and `BRK-B` both resolve; unresolved ones are listed). A period that ended less than 120 days ago sets
`universe.probably_partial` (many companies have not filed yet). Quarter ROE/ROA are labelled "quarter, not annualised".
`shares_outstanding` (dei cover-page shares) was removed: its date is 20-60 days after the period end and multi-class facts are
dimensioned, which was not verified against the live API.

## UI value input

`10B`, `500M`, `2k`, `1.5T`, `20%` (= 0.2) and a decimal comma (`0,2`, `1,5B`) are accepted and the resolved number is shown;
`1.234,5` and `1,234.5` are read by their right-most separator; `1,234` is refused as ambiguous (never silently 1.234 or 1234).
Numbers are built from a decimal exponent (57% = `57e-2`), so there is no float drift. CSV cells that start with `= + - @`
get a leading apostrophe. "Save as W list" saves only the rows shown (the limit) that have a ticker and says how many.
Parsing is in `apps/desktop/src/xscrvalue.ts`, tested by `apps/desktop/tests/xscrvalue.test.ts`.

## Caveats

Fiscal year != calendar year (see `end`); quarter frames are ~91-day durations and Q4 is almost never reported alone (use the
year); XBRL tags differ by company, which is why synonyms are merged and the source concept is shown; the frame holds the
latest value the SEC has for the period (restatements overwrite); the screen is a research aid, not a recommendation.

## Wiring (shared files, done by the lead)

- `app.py` `ROUTE_MODULES`: `"xbrlscreen",`
- `ai_exposure.py` `ROUTES`: `"xbrlscreen": {r"^/api/xscr$": PERSONAL, r"^/api/xscr/concepts$": PUBLIC}`;
  `PUBLIC_WHEN[r"^/api/xscr$"] = lambda q, g: not str(q.get("tickers") or "").strip()` (a typed list is the user's W list);
  `SIDE_EFFECT_WHEN[r"^/api/xscr$"] = lambda q, g: str(q.get("refresh") or "").strip() not in ("", "0")` (forced SEC download);
  optional `PUBLIC_WHEN_REASON` like `/api/nsig`'s.
- `fields.py`: the XBRL_FRAMES_SCREEN row (done).
- `sources_inventory.py` already lists `sources/edgar_frames.py` under `edgar`.
