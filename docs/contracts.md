# Response contracts (C08)

Versioned declarations of the worker's critical JSON responses, validated at runtime and turned into the TypeScript
types the UI uses. Round 1 covers flow 1 (price series and total return) and flow 4 (macro series and CALC) of the
audit plan (`auditoria-2026-11-09/AUDITORIA_E_PLANO.md`, finding A10, section 6); round 2 (C08b) covers flow 2
(statements, DCF / WACC, saved cases), flow 3 (ledger, performance, risk) and flow 5 (the ASK tools), on the same
machinery.

## Contracts in force

| Tag | Route | Screens |
|---|---|---|
| `prices.v1` | `GET /api/prices/<id>` | CHART (and its CSV export), chart grid, MTF, DES, GD, HP, SEAS, TEAR, KRNS oil, panel quote line |
| `total_return.v1` | `GET /api/tr/<id>` | TRA (one security) |
| `tra.v1` | `GET /api/tra?tickers=…&period=…` | TRA |
| `series.v1` | `GET /api/series/<id>` | SERIES (and its CSV export) |
| `calc.v1` | `GET /api/calc?expr=…&years=…` | CALC |
| `fin.v1` | `GET /api/fin/<id>` | FIN (also RAT / KEY), DES, DCF inputs |
| `dcf.v1` | `GET /api/dcf/<T>/calc`, `GET /api/dcf/<T>` | DCF |
| `wacc.v1` | `GET /api/wacc/<T>` | WACC |
| `dcf_cases.v1` | `GET /api/dcf/<T>/cases` | DCF saved cases (personal) |
| `ledger.v1` | `GET /api/ledger` | LEDGER, PORT (personal) |
| `perf.v1` / `perf_stats.v1` | `GET /api/perf`, `GET /api/perf/stats` | PERF, PORT (personal) |
| `risk.v1` | `GET /api/risk` | RISK (personal) |
| `ask_sql.v1` | none (in process) | ASK `run_sql` results |

Every contracted response keeps all the fields it had (the change is additive) and gains:

- `contract`: the tag, e.g. `"prices.v1"`;
- `metadata`: what the data is (below);
- `contract_violation`: only on a degraded response of the installed app (below).
- `manifest` (C12, optional, `ExecutionManifestV1`): the execution manifest the HTTP layer adds after validation
  (an in-process answer may carry the handler's recipe instead). Rules: `docs/manifests.md`.

## Where things live

| File | Role |
|---|---|
| `sidecar/src/personalbb_worker/contracts/core.py` | Types (`Obj`, `F`, `Num`, `Null`, `Arr`, `Map`, `Date`, `Str`, `Bool`, `Lit`, `Any`), compiled validators, `Contract`, the TypeScript emitter. Stdlib only. |
| `contracts/schemas.py` | The declarations. Pure: importing them never loads `config.py`. |
| `contracts/meta.py` | Metadata builders: read the handler's payload, return a new dict (never mutate: handlers may return cached objects). |
| `contracts/meta_fin.py`, `meta_port.py`, `meta_ask.py` | Round-2 builders: statements / DCF / WACC / cases; ledger / PERF / RISK; the ASK `run_sql` result. |
| `contracts/__init__.py` | `respond(path, payload)`, the modes, violation counters, `typescript()`. |
| `app.py` `Handler._run` | The hook: every 200 GET answer goes through `contracts.respond` with the route pattern the dispatcher matched (`RouteTable.match_route`); uncontracted routes pass untouched. |
| `scripts/gen-contract-types.py` | Writes `apps/desktop/src/contracts.gen.ts`; `--check` exits 1 when it is out of date. |
| `apps/desktop/src/contracts.gen.ts` | Generated, type-only (no runtime code, nothing added to the bundle). Do not edit. |
| `apps/desktop/src/api.ts` | `apiContract(tag, path, init)` / `checkContract(tag, body)`: typed GET; warns once on the console when the worker answered another contract or a degraded response. |

## Validation and modes

`PERSONALBB_PROFILE` decides, `PERSONALBB_CONTRACTS=strict|lenient|off` overrides:

- **strict** — profile `dev` or `test` (unit tests, `scripts/dev.ps1`, `scripts/pbb_sandbox.py`): a violation raises
  `ContractViolation`; the request fails with HTTP 500 and the message names the field (`bars[3].close: NaN`).
  A metadata builder that crashes fails the request too.
- **lenient** — installed app (profile unset): the user still gets the data. The violation is printed to the worker
  console (first 20 per contract, then one in 100; `contracts.violations()` counts them), every NaN/±Inf becomes
  `null`, the metadata is then rebuilt from the cleaned payload (a nulled close counts in `missing_values`, `asof`
  skips it), and the response carries `contract_violation: {contract, count, errors[≤10], note}`.
- **off** — kill switch: the payload passes untouched (no metadata).

What is validated:
- **HTTP answers** of contracted routes, in the mode above (strict in dev and test).
- **In-process results handed on by the ASK tools and the MCP bridge** (`ai.api_get(..., contract=True)` from
  `api_get` / `read_panel` and `mcp.h_get`; `ai.run_sql` → `ask_sql.v1`), through `contracts.in_process` /
  `contracts.ask_sql`. Their mode is `contracts.in_process_mode()`: **lenient in every profile except
  `PERSONALBB_PROFILE=test`** (strict, for the unit tests); `PERSONALBB_CONTRACTS=off` switches it off. The MCP bridge
  always passes `lenient`. A degraded result keeps `contract_violation`, is logged to the console, and the ASK `[Tn]`
  header says `DEGRADADO`.
- **Every JSON answer and ASK stream event** goes through `contracts.dumps`: a NaN / ±Inf anywhere, on a contracted
  route or not, becomes `null`, is logged with the path (no query string) and counted under `violations()["json"]`.

Excel `BDH` and other modules calling a handler directly still get its usual payload. Cost: about 25 ms for 25 years
of daily bars (6 300 bars), against about 9 ms for `json.dumps` of the same payload.

Rules every contract enforces:

- **Absence is not zero.** A missing value is `null` (or absent), never 0: a B3/US/crypto/index/FX `close` or
  `adj_close` of 0 or less is rejected (`a missing value is null, not 0`), and a zero `open`/`high`/`low` there is
  nulled with a note. Commodities (WTI was negative in 2020), Yahoo futures and indices, a Yahoo id whose class could
  not be read, and CIX levels get no positivity rule. A null value is counted in `metadata.missing_values` with
  `missing_reason`.
- **NaN / ±Inf are rejected** in declared numbers *and* in undeclared keys (`json.dumps` would write the invalid JSON
  tokens `NaN` / `Infinity`). Non-JSON types (a `date` object turned into a string by `default=str`) are rejected too.
- Dated arrays (`bars`, `obs`, TRA `dates`) are strictly ascending, one entry per date (charts reject anything else).
- `dates`, `tr`, `pr` of a TRA item have the same length.
- A flag never comes without its reason: `stale ⇒ stale_reason`, `partial ⇒ partial_reason`, `missing_values > 0 ⇒
  missing_reason`, and every null among `currency, unit, frequency, calendar, asof, published_at, ingested_at` has an
  entry in `metadata.null_reasons`.

## The metadata block (`DataMetadataV1`)

| Field | Meaning |
|---|---|
| `currency` | ISO code of money values (BRL, USD…). **Rule:** null for an index (points / base 100: CDI, IBOV, ^N225, CIX) and for a rate (`percent`, e.g. ^TNX); the quote currency stays in `security.currency`. TRA compares only the items that have one. |
| `unit` | `BRL/share`, `% a.a.`, `índice`, `US$/bbl`… |
| `frequency` | `D` `W` `M` `Q` `A`. SERIES: normalised from the source's `freq` or inferred from the dates. |
| `calendar` | `B3`, `NYSE`, `exchange` (the listing exchange, Yahoo/commodities), `calendar_days` (crypto 24/7), `publisher` (release dates of a macro source). |
| `measure` | `price`, `index`, `percent` (a rate or share) or `level`, so an index is never read as a rate. An FX quote (R$/US$, R$/EUR) is a `price` in both `/api/prices` and `/api/series`; Yahoo yield indices (^TNX, ^TYX, ^FVX, ^IRX) are `percent`. |
| `adjustment` | Basis of `close` / `adj_close` (prices) or `value` (series, TRA): `unadjusted`, `split_adjusted`, `total_return`, `as_published`, `mixed`; `note` in words. |
| `transformation` | `none`, `rebase` (TRA), or the CALC expression. |
| `asof` | Date of the last value up to today (IMF WEO projections dated later are counted in a note, not used as `asof`). |
| `published_at` | Official publication date when the source gives it (none of round 1's sources do; the reason says so). |
| `ingested_at` | When the worker collected the data. |
| `stale` / `stale_reason` | The data may not be current: a cached copy was served after a failed refresh (payload `stale_reason`, e.g. brapi answering from its cache, or an error with the exact phrases "servindo cache" / "falha ao atualizar — dados em cache" as macroseries/markets write them; "sem dados em cache" does not count), or the last value is old: more than 5 calendar days for B3/NYSE/exchange, 2 for crypto. A source that failed while a fallback delivered fresh bars (Tiingo → Yahoo/Polygon, brapi → FRED for WTI/BRENT) is a `notes` entry ("fonte: …"), not stale. |
| `partial` / `partial_reason` | Something asked for is missing: no bars, B3 proceeds not read (`adj_close = close`), TRA history shorter than the period, tickers without data, items ending on different dates. |
| `missing_values` / `missing_reason` | Null values in the series. |
| `revision` | SERIES: whether revisions are recorded (VINT: ALFRED for FRED, local capture for SGS/IPEA/IMF…; daily series and PTAX/ECB fixings are not). |
| `usage` | `export` (allowed?), `export_note` (e.g. personal use only), `ai_class` (`public` / `personal` / `never`, from `ai_exposure.route_class`; a CIX custom index makes it personal) and the `licences` of the sources, read from the SOURCES registry (`connectors.py`). The policy is not duplicated. |
| `null_reasons` | Why each null metadata field is null. |
| `notes` | Free notes: source failures behind a fallback, nulled zero prices, macro series notes, projections, CALC warnings (a rate mixed with an index or level, rates of different periods — % a.a. with % a.m./% a.d. —, frequencies aligned on the lowest; frequencies are inferred by `ecst.infer_freq`, as CALC and ECON do). |

### What round 1 made explicit (flow 1 and flow 4)

- `/api/prices` B3 proceeds: `dividends_status` (`fetched`, `not_fetched`, `failed`, `unavailable`) and
  `dividends_note`. With a COTAHIST import from the last 4 days brapi's bars are not needed, but its proceeds and share
  events are: any cached brapi answer serves, an expired one included (`brapi.cached_quote`); brapi is asked once
  only when nothing is cached. The series is `partial` (`adj_close = close`) only when that fails, when brapi's answer
  carries no proceeds, or in fixtures mode. CHART shows the reason when ADJ or a total-return comparison is on.
- B3 COTAHIST restated in the worker (user decision, 2026-11-10): raw COTAHIST bars are converted to today's shares
  with brapi's share events (DESDOBRAMENTO / GRUPAMENTO / BONIFICACAO), by the rule TRA uses
  (`totalreturn.current_unit_factors`: divide by every event whose last cum date is on or after the bar), and
  `cotahist_units` is `"current"`; `adjustment.close` is `split_adjusted`. CHART, its CSV export and TRA read the
  same closes (TRA does not convert a second time).
  - `close_raw` (B3 only) is the as-traded close of a restated bar; `close` is in today's shares. B3 bars carry **no
    `split_adj`**: that field keeps its US meaning everywhere — US `close` is as traded and `close / split_adj` gives
    today's shares. Code that needs the as-traded B3 price reads `b.get("close_raw") or b["close"]` (OBT nominal
    closes, HIVG backfill spot, ALGO/LEAN `raw_close` with `raw_traded` for market caps; DES no longer divides a bar
    that has `close_raw`).
  - Where `price_bar` holds both a COTAHIST and a brapi row for the same date, the restated close must match
    brapi's within 1%; otherwise an event is missing from brapi's list: `cotahist_check` gives the date and the two
    prices and `adjustment.close` is `mixed`.
  - Only when the events cannot be read (brapi answered without `dividendsData`, or nothing cached and the request
    failed) do the bars stay as traded (`cotahist_units: "raw"`, `adjustment.close: "mixed"` next to brapi bars); the
    proceeds going ex on those raw bars then use their declared amount (`rate_declared`), so `adj_close` never
    divides a current-share dividend by a raw price. `brapi._ingest` writes `dividends` / `share_events` only when the
    answer carries `dividendsData` (cache version v4), so "not reported" is told from "none".
  - With a COTAHIST import from the last 4 days, a cached brapi answer serves for proceeds and events only while under
    7 days old (note "proventos do cache de …"); an older one is refreshed, and kept with the note "eventos do cache
    de <date>" only when the refresh fails.
  - Volume is not converted: `metadata.volume_unit` says what it is — COTAHIST stores the traded amount in R$ (VOLTOT),
    brapi/Tiingo/Yahoo shares, crypto units of the base asset (B3 mixed history: "misto").
  - Excel `BDH` (xl.py) reads the same bars: its closes on COTAHIST dates are now in today's shares too.
- `/api/prices` `stale_reason`: brapi answered from its cache after a failed refresh (`stale_error`).
- TRA: Yahoo ids (`.YF`, SAP.DE, EURUSD=X) are kind `yf`: exchange calendar, the security's sessions per year (252;
  FX 260) for volatility, cash dividends reinvested on the ex date for equities/ETFs/funds.
- TRA: items in different currencies (returns in local currency, no conversion), items ending on different dates,
  tickers without data and B3 items without proceeds are flagged in `metadata` and listed in the TRA note line; the
  status badge turns stale when an item is stale.
- SERIES: frequency in the legend; stale from the metadata. CALC: warnings and stale inputs under the inputs table.
- CSV exports of CHART, SERIES, CALC and TRA are offered only when `metadata.usage.export` is not `false` (all round-1
  sources allow it today).

### What round 2 made explicit (flows 2, 3 and 5)

- **Statements (`fin.v1`).** Money values are in `metadata.statement.scale` (CVM `MIL` = thousands, `UNIDADE` =
  units; SEC normalised to millions); `scale_factor` turns them into currency units. A line item absent from a
  column, or null there, was not reported (counted in `missing_values`); a reported 0 is 0.
  `metadata.statement.columns[]` gives each column's basis (`instant`, `quarter`, `ytd`, `annual`, `ttm`; CVM 4T* is
  derived = year − 9 months), `available_at` (CVM DT_RECEB / SEC first filed), the CVM version and the restated
  flag; `published_at` is the newest column's receipt date. A stale CVM/SEC file copy (`cached_file` `meta.stale`)
  is stale. RAT / KEY: a market cap of 0 is null (unknown); their `col_meta` / `restated` / `multi` may be null.
- **DCF / WACC (`dcf.v1`, `wacc.v1`)** declare C07's point-in-time block (`docs/dcf-point-in-time.md`); the rules
  check the data, not only the producer's own flags:
  - mode `current` ⇔ no asof;
  - `historical`: no component (DCF) or input (WACC) with basis `current` or `hybrid: true`;
  - `hybrid`: the components with basis `current` are exactly the hybrid list, each marked, and there is one at least;
  - a value is null ⇔ its basis is `missing`; a `historical` value is never dated after asof, and no `available_at`
    of a non-hybrid component is either;
  - complete coverage: no required component is missing — statements, net debt (FCFF) or book equity (RIM), shares,
    price, the rate, and unless the user typed the rate its parts (RIM: rf, beta, erp, crp; FCFF also tax, e, d, and
    kd unless D is a number ≤ 0);
  - a numeric `result.wacc` needs every required WACC input, whatever the status says;
  - as of a date, every filing was received by asof and ends by asof; `basis.price.date` and the balance sheet /
    share count dates are ≤ asof unless that component is a marked hybrid fallback.
  - `metadata.point_in_time` summarises asof, mode, coverage, missing, hybrid, stale; incomplete coverage is partial.
    WACC metadata has no currency (a rate). Minorities and non-operating assets absent from the filings are 0 with
    basis `convention` and the note "zero assumido (não reportado)" in `pit.components` (never a silent zero).
  - Typed `price`, `shares` or `exit` ≤ 0 are refused (400); saved case summaries never store NaN/±Inf.
- **Portfolio (`ledger.v1`, `perf.v1`, `perf_stats.v1`, `risk.v1`, `dcf_cases.v1`) is personal data.**
  `usage.ai_class` comes from `ai_exposure`; `usage.export_note` = `meta.PERSONAL_NOTE` ("dados pessoais: exportação
  só para uso próprio (arquivo local); não compartilhar; o ASK só lê com a permissão em ASK → Ajustes").
  `metadata.portfolio` states the base currency (BRL), the currencies held, the FX basis, which fields are TWR and
  MWR, what counts as an external flow (never return), the valuation date, missing prices (a held position without a
  price — a 0 or NULL close included — is missing, never 0) and excluded entries.
  - LEDGER totals are in BRL (lead decision, 2026-11-10): `market_value` converts each position's `mv` at the latest
    PTAX sell (closing) on or before its `last_date` (the basis RISK uses; `fx` lists the rate used, positions carry
    `fx_rate` / `fx_date` / `mv_brl`, `market_value_by_currency` keeps the local sums); `income` converts each
    DIVIDEND / JCP at its date's PTAX; the MWR (LEDGER and PERF `metrics.mwr`) converts every flow at its date's PTAX.
    Without a rate the total is null with `market_value_reason` / `income_reason` / `mwr_reason` — never an
    unconverted sum (the contract rejects one).
  - PERF's TWR still uses BRL entries only (the others are listed in `excluded`).
  - `trade_date` is stored as an ISO date (`20260105` becomes `2026-01-05`; anything else is a 400).
- **ASK tools (flow 5).** `api_get` / `read_panel` results of contracted routes start with `contract` and `metadata`;
  `run_sql` returns `ask_sql.v1` (tables read, class — personal when any table read is —, the newest date and
  `ingested_at` found in the rows). The `[Tn]` header reads `fonte … · data <metadata.asof> · contrato: … ·
  publicado: … · DESATUALIZADO: … · PARCIAL: … · dados pessoais · DEGRADADO: …`. The exposure policy is unchanged.
  QL cells never carry NaN / ±Inf.
- **Structured stale.** `macroseries.prices` and Yahoo (`markets.prices`, `.YF`) set `stale_reason` when a cached copy
  was served after a failed refresh; `meta.cache_stale`'s text markers remain only as a fallback.
- UI: FIN, PERF, PORT, LEDGER, RISK and WACC call `apiContract`. PORT shows the BRL market value (and each currency
  when there are several), missing prices and a missing PTAX in pt/en; PERF and FIN show stale data.

## Adding or changing a contract

1. Declare the body in `contracts/schemas.py` with the exact route pattern(s) of `ROUTES_GET` (also the key
   `ai_exposure` classifies). Reuse `METADATA`; add a builder in `meta.py`. Prefer optional (`required=False`) for
   fields not every branch returns; `open=True` for objects with per-market extra keys.
2. Breaking change (removing or retyping a field, changing a unit): new version (`Contract("prices", 2, …)`), keep v1
   registered until every caller moved; additive fields stay in the same version.
3. `python scripts/gen-contract-types.py`, then use the type in the UI: `apiContract("prices.v1", path, { signal })`,
   or `api<PricesV1>(path)` where the panel is in the boot chunk. `contract` and `metadata` are required by the
   validator but optional in TypeScript (`F(..., ts_optional=True)`): an older worker answers without them, so read
   `metadata` with `?.`.
4. Tests: `sidecar/tests/test_contracts.py` (round 2: `test_contracts_r2.py`) (valid payload, null vs zero, NaN, stale/partial, strict vs lenient) and
   `test_contracts_gen.py` fails while `contracts.gen.ts` is out of date or contains runtime code.
5. Manifests (C12): add the tag to `manifest.FLOWS` (flow name, module, an inputs function; a clock function when the
   answer depends on today; a `missing` list for what it reads and does not hash). A contracted route without a FLOWS
   entry would carry no manifest: `test_manifest_flows` fails until both sides match (see docs/manifests.md). The
   panel that exports the answer passes its manifest to `v.setExport(fn, { manifests: [d.manifest] })`.

The machinery is deliberately small and stdlib-only. A schema library (pydantic, or JSON Schema plus a generator) can
replace `core.py` later without changing the declarations' role: `schemas.py` is the single source, `meta.py` stays.
