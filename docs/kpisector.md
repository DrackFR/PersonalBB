# IFS — industry statistics read by AI (`kpisector.py`)

One operating-KPI table across a company's listed industry peers (stores, openings, countries, members, fleet…),
built from what the AI reader of `dockpi.py` found in each company's own releases. It stands in for Bloomberg's IFS
and the operating panels of BI <sector>, which there are collected by analysts. Screen: `IFS <TICKER>`
(`apps/desktop/src/functions/ifs.ts`). Reader contract: `docs/dockpi.md`.

## Peers

TradingView industry classification through `compfree` (`lookup` + `find_peers(…, "industry", "market")`): the same
industry on the same market, or the sector when the industry has fewer than 3 companies (`level: "sector"`), one share
class per company, BDRs left out. `find_peers` keeps the n−1 companies closest in market cap; the company itself is
added and the list is sorted by market cap, largest first. Market cap is in the market's own currency (BRL for B3,
USD for the US); the two markets are never mixed. Only B3 and US tickers are accepted (dockpi reads CVM and SEC
documents only). Limits: TradingView's classification is broad and sometimes odd (a holding can sit in a different
industry); the screener is unofficial, delayed and cached for 6 h by compfree.

## Routes

### `GET /api/kpisector/<ticker>?n=12`

Never calls the model. `n`: peers listed, company included (2…30, default 12).

```
{ ticker, industry, level: "industry"|"sector", sector, currency, source, as_of,
  peers: [{ticker, name, mcap, currency, self, read, documents_read, last_read_at, latest: {title, date, url} | null}],
  table: {
    keys: [{id: "<key>|<basis>", key, label: [pt, en], basis: "stock"|"flow"|"change",
            unit (the common unit string, else null), same_unit, companies, period (when all share one), total}],
    rows: [{ticker, name, values: {"<key>|<basis>": {value, unit, period, label, quote, source: {url, title, date, kind}}},
            countries: [{name, units, period, new}]}] },
  coverage: {read, total},
  plan: {unread, max_default: 6, max_cap: 12, calls},
  job: {state: "idle"|"running"|"done"|"error"|"interrupted", ticker, industry, max, done, total, cost,
        items: [{ticker, name, outcome: "pending"|"running"|"read"|"cached"|"skipped"|"error", reason, cost, kept?, title?, date?}],
        stopped: null|"budget"|"consent"|"disabled"|"nothing_to_read", error, started_at, finished_at},
  ai: {state: "ready"|"disabled", reason?}, note: [pt, en], errors: [..], fixture? }
```

Table rules:

- only company-wide KPIs (`scope` null), never the free-label key `other`;
- one column per KPI key and basis that at least **2** companies report;
- each company's newest period of that key and basis (dockpi `merged`), with its own unit string and its quote;
- nothing is converted. `same_unit` is true only when every company writes the identical unit string; `total` is the
  plain sum only then, for the same period, for an additive key (units, openings, members, employees, fleet,
  capacity, GMV…; never countries, rates, prices or changes);
- a company with nothing read has an empty `values` (the screen shows —, never 0);
- `countries`: the company's units by country (and new countries) from dockpi `countries`.

### `POST /api/kpisector/read  {ticker, max?}`

Starts one background job (a thread; one job at a time in the whole worker) that reads, sequentially and largest
first, the latest release of up to `max` peers (default 6, capped at 12) with nothing read yet, by calling
`dockpi.read(peer)`.

- `{disabled: reason}` without an Anthropic key or the AI consent (nothing starts), and in fixtures mode
  (`"modo fixtures / fixtures mode"`);
- `{already_running: true, job}` while a job runs;
- `{started: true|false, job}` otherwise (`false` when every listed peer already has a reading).

Per peer: `read` (cost recorded), `cached` (the document was already read: no call), `skipped` (already read since
the job started; no release found — `LookupError`; budget or consent refusal), `error` (anything else; the job goes
on). The job **stops at the first budget refusal** (`aibudget.BudgetError`) or consent refusal; the peers left are
marked skipped. `cost` is the sum of the recorded costs (US$).

State is kept in memory and in kv `dockpi:sectorjob` (dockpi namespace, PERSONAL). A restarted worker shows the
last job; one stored as running is shown as `interrupted`.

## AI spend rule

The model is reached only from the POST, on the user's click — never from the GET, never on a timer. Worst case
per click: **`max` model calls (≤ 12)**, one `kpi_extract` call per peer through `dockpi.read` (cheapest model,
`MAX_TOKENS` 12 000, the user's key, inside the daily AI ceiling and the per-call limit of `aibudget`). A document
with no readable text costs no call. The screen shows the number of calls before the click.

## Fixtures mode

GET returns a synthetic sector: the asked ticker as dockpi's fixture company plus `FIXB3` and `FIXC3`, each answer
run through `dockpi.verify` against its own synthetic text (one KPI reported by one company only, to show that it
is left out; different unit strings, to show `same_unit: false`). POST is disabled.
