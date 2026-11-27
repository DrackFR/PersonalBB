# TSSTORE: local time-series store and collector (PL-1)

The personal "ticker plant". A collector captures, on a schedule, what the free sources will not serve again later:
1-minute bars are kept by Yahoo for about 7 days, and the end-of-day quote shows what a source said at the time. It
writes them into an append-only local store with stable ids, so the history still exists in ten years. Code:
`sidecar/src/personalbb_worker/tsstore.py`. Tests: `sidecar/tests/test_tsstore.py`. Mirror to Supabase: PL-2, against
the contract below.

## Layout

```
DATA_DIR/tsstore/
  catalogue.sqlite                       the catalogue (an own SQLite file: OWN_DATABASE, never personalbb.sqlite)
  .lock                                  one collector per store across processes
  bars_1m/2026/11/bars_1m-2026-11-27.csv.gz
  bars_1m/2026/11/bars_1m-2026-11-16-2.csv.gz     a later version of the 16th (part 2)
  bars_5m/2025/10/bars_5m-2025-10-01.csv.gz       roll-up of an old 1-minute day
  eod_quote/2026/11/eod_quote-2026-11-27.csv.gz
```

- A partition is one dataset day: `<dataset>/<yyyy>/<mm>/<dataset>-<yyyy>-<mm>-<dd>[-<part>].<ext>`. The day is the
  bar's **UTC** date for bar datasets (US after-hours cross midnight UTC and land in the next day's file) and the
  session date for `eod_quote`. `part` is absent for the first file of a day; `-2`, `-3`… are later **versions**.
  Splitting a day across several files does not happen: a day of 200 securities is about 1.4 MB.
- `DATA_DIR` is not covered by the daily state backup (`backup.py` copies `STATE_DIR`). The PL-2 mirror is the
  store's off-machine copy. In dev, `dev.ps1` shares `PersonalBB-Dev\data\shared` between checkouts, but no collector
  runs there (see "When it runs").

## File format (decision)

`csv.gz` is the default and the only format the collector writes:

- gzip (level 9, header mtime 0, no file name) of UTF-8 CSV with LF line ends;
- a header row with the column names, then rows sorted by `(sec_id, ts)`;
- numbers in Python's shortest round-trip form (`repr`, whole numbers without `.0`); a missing value is an empty
  cell, never 0; NaN and ±Inf are never written.

Why this format:

- **Standard library only.** Writing and reading need only `csv` and `gzip`, so the store keeps collecting without
  any pack.
- **Readable for decades.** Any tool reads gzip CSV: a spreadsheet after unzipping, DuckDB, pandas, R, PostgreSQL
  `COPY`.
- **Deterministic.** Equal content gives equal bytes and an equal sha256. A re-closed or re-registered day is
  recognised as the same file.
- **Small enough.** Measured at 13 bytes per 1-minute bar (below). Parquet would be smaller, but it cannot be read
  without a library.

Columns are read by their header name, so a later schema version can add columns without breaking old files.
`schema_version` in the catalogue says which declaration a file follows.

**Parquet (optional):** with the `bigdata` pack installed and the setting `compact_parquet` on (off by default),
closed csv.gz days older than 30 days are rewritten as Parquet (zstd). The Parquet file is a new version that
supersedes the csv.gz one, and `format` records which a file is. The cost: **a compacted day can then only be read
while the pack is installed** (read_bars reports such a day as unreadable instead of guessing). This is why it stays
off by default. It has never run here: the pack is not installed in this checkout, so its test
(`ParquetTest`, `skipUnless` the pack) is skipped.

### Columns

`bars_1m`, `bars_5m`, `bars_1h` (schema 1):

| column | type | meaning |
|---|---|---|
| `sec_id` | text | the worker's stable security id (`PETR4`, `AAPL.US`, `BTC-USD.CRYPTO`, `USDBRL.FX`, `SAP.DE.YF`) |
| `ts` | int | bar start, Unix seconds UTC |
| `open` `high` `low` `close` | num | as the source gave them (B3 / US as traded; no adjustment applied) |
| `volume` | num | the source's volume (Tiingo IEX: IEX only; crypto: base units); empty when unknown |
| `n` | int | how many 1-minute bars went into the bar (1 for raw bars; fewer than 5 in a 5-minute bar means minutes without trades) |
| `src` | text | source code: `yahoo`, `brapi`, `coinbase`, `binance`, `tiingo_iex`… (`yahoo+brapi` after a roll-up mixing them) |
| `cap` | int | when the row was captured (Unix seconds) |

`eod_quote` (schema 1): `sec_id, ts` (the session's 00:00 UTC), `session` (date), `last, prev, chg, pct, open, high,
low, volume, quote_time, currency, src, cap`. These are the fields of `quotes.row_from_bars`: the COT row, the same
price path as CHART and W.

## The catalogue (`tsstore/catalogue.sqlite`)

| table | what |
|---|---|
| `partition` | one row per file: `path` (relative, forward slashes, PK), `dataset`, `day`, `part`, `state` (`open` \| `closed` \| `superseded` \| `dropped`), `format` (`csv.gz` \| `parquet`), `bytes`, `rows`, `sha256` (of the closed file; null while open), `min_ts`, `max_ts` (ISO 8601 UTC), `closed_at`, `schema_version`, `superseded_by`, `origin` (`capture` \| `rollup` \| `compaction` \| `mirror`), `file_present`, `changed_at`, `seq` |
| `dataset` | `id`, `title`, `kind`, `schema_version`, `columns` (JSON), `retention` (JSON `{keep_days, then, into}`), `sources` (JSON list), `personal` (1), `interval_s` |
| `coverage` | per dataset, security and UTC day: the intervals a successful source answer vouched for (`rows` = bars it held, 0 = the source answered with none) |
| `gap` | uncovered spans of expected sessions, recorded when a day closes: `reason`, `detail`, `filled_at` / `filled_rows` when later data covered them, `seq` |
| `day_state` | which dataset days are closed and how many gaps they had |
| `watch_span` | from which day to which day each security was followed (gaps are only expected inside a span) |
| `id_map` | the id mapping used at capture time: `sec_id`, `ticker`, `market`, `isin`, `figi`, `cnpj`, `cik` (blank when unknown), `first_seen`, `last_seen`, `seq` |
| `attempt` | per dataset and security: last try, last success, failures in a row, last error, the EOD target session and tries |
| `retention_log` | every roll-up, drop, superseded-file removal and compaction: when, what (path, day, rows, bytes), into which file, why (`age`, `budget`, `settings`) |
| `run_log` | each capture pass: start, end, complete, ok / failed / deferred counts, rows |
| `pending_write` | the write journal (below) |
| `meta` | `seq` (the change counter), `first_day`, `last_complete_pass` |

`seq` is a catalogue-wide counter, raised on every change of a partition, gap or id_map row. It is the mirror's
cursor.

## States and immutability

- **open**: the day may still receive rows. Its file is rewritten (temp file, fsync, rename) when a capture adds or
  updates rows; for a bar already stored, the source's latest value wins (the bar still forming, a late volume).
- **closed**: immutable. Closing computes `sha256` of the file as it is; the path does not change. Rows a closed day
  lacks (data a source served late, a streaming source) make a **new version** (`part + 1`, closed at once) holding
  old + new rows. The old row becomes **superseded** (`superseded_by`). A closed day is never rewritten in place, and
  a changed value of a bar already stored in a closed day is not applied (the stored value is what the source said
  at capture time).
- **superseded**: the file stays on disk for 7 days (`SUPERSEDED_KEEP`), so the mirror can still fetch it. Then it
  is deleted: `file_present = 0`, and a `delete_superseded` row goes into `retention_log`.
- **dropped**: removed by retention or the budget. The row stays, `file_present = 0`, and `retention_log` says why
  and into which file it was rolled.

## The contract with PL-2 (as built)

Python API in `tsstore.py`:

| call | returns |
|---|---|
| `changed_partitions(cursor=0, limit=500)` | `{partitions: [rows of partition, all columns], cursor, more}`: rows with `seq > cursor` and `state != 'open'` (closed, superseded, dropped) in `seq` order. Pass `cursor` back next time. |
| `open_partition(path) -> bytes` | the bytes of a closed or superseded file still on disk, checked against its `sha256` (`LookupError` if not there, `ValueError` on a mismatch) |
| `register_partition(path, data, meta)` | restore on another computer: `meta` is the mirror's copy of the partition row. Checks the path shape, dataset / day, and that `sha256(data) == meta["sha256"]`; writes atomically; catalogues it `closed` (or `superseded`, as meta says) with `origin = 'mirror'`. Same bytes again: `{"status": "same"}`; different bytes on a live path: `ValueError`. |
| `bytes_by_dataset()` | `{dataset: {bytes, files, rows, open, closed, superseded, dropped}}` (bytes and files of files on disk) |
| `datasets()` | the `dataset` table, JSON fields decoded |
| `id_map(cursor=0)` | id mapping rows changed after cursor |
| `gaps(cursor=0, limit=1000)` | gap rows changed after cursor |

The mirror never needs the open files. Closed days are immutable, and a correction always arrives as a new path. A
`dropped` row tells the mirror that the local copy is gone. The mirror may keep its own copy longer; the local budget
does not bind it.

Deviations from the brief's contract (additive only):

- `partition` has extra columns `part`, `superseded_by`, `origin`, `file_present`, `changed_at`, `seq`.
- `min_ts` / `max_ts` / `closed_at` are ISO 8601 UTC text.
- `dataset` has extra `kind`, `columns`, `interval_s`. The brief's "retention rule" is the JSON column `retention`
  and its "source list" is `sources`.

## Datasets and default retention

| dataset | captured | default retention | then |
|---|---|---|---|
| `bars_1m` | yes: `intraday.fetch(sec, "1m", …, mt5=False, keep=False)` | 365 days | rolled into `bars_5m` |
| `bars_5m` | no (roll-ups) | 5 years | rolled into `bars_1h` |
| `bars_1h` | no (roll-ups) | kept | dropped only by the budget, oldest first |
| `eod_quote` | yes: `quotes._fetch_row` (the COT row through `app.h_prices`) for B3, US and weekday markets | kept | never dropped by the budget |

`retention_days` in the settings overrides `bars_1m` and `bars_5m` (7 to 36 500 days).

**Roll-up** (`rollup_rows`): open = the first, high = the max, low = the min, close = the last, volume = the sum
(empty when every input is empty), `n` = the count of base bars. An empty bucket has no row: nothing is invented. A
5-minute read of a day still held at 1 minute is aggregated on the fly by the same function, and it gives the same
bars (tested).

### Measured size (synthetic data of realistic shape)

The synthetic day has 200 securities:

- 120 B3 names, 480 minutes each: 60 liquid with a bar in 98 % of minutes, 60 small caps with 60 %;
- 60 US names with pre/post market, 960 minutes at 55 % fill;
- 20 crypto pairs, 1 440 minutes, always a bar.

Prices follow a random walk on the right tick, and volumes are log-normal. The script was run through
`scripts/pbb_sandbox.py`. Results:

| | rows / day | csv.gz / day |
|---|---|---|
| `bars_1m` | 106 179 | **1.39 MB** (13.1 B/row; plain CSV would be 7.8 MB) |
| `bars_5m` (roll-up) | 28 547 | 0.43 MB |
| `bars_1h` (roll-up) | 2 400 | 0.05 MB |
| `eod_quote` (180 rows) | 180 | 0.6 kB |

Per year, with 252 sessions and crypto on 365 days:

- `bars_1m`: ≈ 0.40 GB;
- `bars_5m`: ≈ 0.13 GB;
- `bars_1h`: ≈ 0.013 GB.

After 10 years with the defaults the store holds ≈ **0.96 GB** (1 year of 1-minute, 4 more of 5-minute, 5 more of
1-hour bars, plus EOD rows). That is well under the 8 GiB default budget. The budget only matters for much larger
watch lists or a longer `retention_days`.

## Budget

`budget_bytes` (default 8 GiB, setting `budget_gib` 0.25–4096) counts every file on disk (open, closed, superseded).
Each pass, after the age rules, a store over budget is trimmed down to 90 % of the budget, in this order:

1. delete every superseded file;
2. roll up the oldest closed `bars_1m` days early;
3. roll up the oldest `bars_5m` days early;
4. drop the oldest `bars_1h` days.

Every step writes a `retention_log` row with reason `budget`. `eod_quote` is never dropped. If the store is still
over budget (the open days alone exceed it), capture of `bars_1m` pauses. The status says `over_budget`, and the
skipped securities are counted as deferred.

## Capture

### What is captured

The **watch set** is the union of:

- W lists as synced to ALRT (`alert_watch`);
- open ledger positions (quantities replayed from `ledger._active()`; no prices or PTAX fetched);
- enabled SALT price rules with a ticker (`salt_rule`);
- the setting `extra`.

It excludes `exclude` and CIX custom indices, and is capped at `max_securities` (300). Ids are canonicalised with
`markets.route` (`petr4` becomes `PETR4`, `btc-usd.crypto` becomes `BTC-USD.CRYPTO`).

### When

The loop wakes up every 5 minutes. A security is **due** once per completed session: 30 minutes after its capture
window ended, when no successful fetch happened since. Capture windows:

| calendar | securities | capture window |
|---|---|---|
| B3 | B3 tickers and IBOV | session + 15 min |
| US | `.US` | 04:00–20:00 New York, through Yahoo with pre/post market |
| weekday | YF, FX, commodities, indices with a Yahoo intraday symbol | whole UTC weekdays |
| 24x7 | crypto, perps | every 6 hours |

The calendars come from `markethours` (B3 sessions, NYSE holidays, US daylight time).

The collector asks for `1d` when it already holds the session before and no newer session has started. Otherwise it
asks for `5d` (US `1dx` / `5dx`). This is how it backfills what the source still serves when the app starts again.
A holiday the calendar does not know is not asked for again: a successful answer settles the session, bars or not.

### Politeness

- One fetch at a time, 1 s apart, through `net.py` (per-source throttles, breakers, retries, download cap).
- The collector waits while any interactive download is in flight (`admission.DOWNLOADS`). After 30 s it leaves the
  security for the next pass.
- Failures back off: 30 min, doubling up to 6 h.
- Ids with no intraday market (CDI, IPCA) are asked again only weekly.
- US EOD rows are limited to 30 per hour, because the price path may spend the Tiingo free plan's hourly budget.
- US intraday goes to Yahoo (the `x` ranges), not to Tiingo's small free budget.
- A pass stops fetching after 20 min.

### No MetaTrader 5, no kv pollution

`intraday.fetch(…, mt5=False, keep=False)` skips the user's terminal. It reads the kv cache, so a fetch the user just
made is reused, but it never writes the cache: big 5-day answers do not land in `personalbb.sqlite`.

### Ids

`id_map` records what is known locally at capture time:

- ISIN and CNPJ from the `security` table;
- CIK from `us_security`;
- FIGI from an OpenFIGI answer `secmaster` already cached in kv.

Nothing is fetched to resolve an id.

## Gaps

A dataset day closes when two conditions hold:

- now ≥ the day's UTC end + 30 h;
- a complete pass (nothing deferred) ran at least 6 h after the day's end.

A day closes in any case a week after its end.

When it closes, every security followed that day (`watch_span`) has its expected regular sessions (`sessions()`)
compared with the coverage. Each uncovered span longer than 2 minutes becomes a `gap` row. **Nothing is estimated or
filled in.** Reasons:

| reason | meaning |
|---|---|
| `collector_off` | no capture pass ran while the source still served that span (the app was closed) |
| `source_error` | the last attempts failed (`detail`: the error) |
| `no_data` | the source answered for that session with no bars (illiquid name, or a source problem) |
| `not_served` | the source answered without that span |
| `not_applicable` | the id has no intraday market |

A holiday is no gap. If data covering a gap arrives later (a late source answer, a streaming source), the gap gets
`filled_at` and stays recorded. `read_bars` returns the gaps that overlap the range asked for.

## Crash safety

Every file is written to a temp file in the same folder, fsynced and renamed over the target. Before the rename, a
`pending_write` row records the intent (update open, new open, new closed, new version, rollup, mirror, compact). The
catalogue row is written after the rename, in one transaction that also deletes the pending row. Coverage, the
statement that a security's session is held, is written only after its rows' file is in place.

`recover()` runs once per process before the first pass:

- temp files (`.*.part`) are removed;
- a pending write whose file arrived is completed from the file. The file is whole, because the rename is atomic;
- a pending write whose file never arrived is forgotten. Its securities are still due, and the next pass fetches and
  merges without duplicates;
- files of dropped partitions are deleted;
- open partitions are re-measured from their files.

The catalogue runs with `journal_mode=WAL` and `synchronous=FULL`.

## Read path

- `read_bars(sec_id, interval, start, end)` reads `{bars, partitions, gaps}` from the finest stored dataset that
  divides the interval, day by day. Every bar carries `dataset` and `src`. At most 31 days of 1-minute bars per call
  (400 days at 5 minutes, about 10 years at 1 hour).
- Route `GET /api/tsstore/bars/<id>?interval=1m&from=…&to=…` (Unix seconds or `YYYY-MM-DD`, UTC). Class: personal.
- **intraday.py hook:** `GET /api/bars/<id>?…&stored=1` (`intraday.bars(…, stored=True)`) returns the source's bars
  first, then stored bars for the part of the window before the source's first bar. Every bar is labelled
  `origin: "source" | "store"`, and `stored: {bars, from, to, gaps, note}` sums up what came from the store.
  - The hook is off when `intraday.STORE_HOOK = False` or the setting `read_hook` is off.
  - Without `stored=1` nothing changes. No UI panel passes it yet.
  - The ASK assistant cannot pass `stored` without the personal-data permission (`ai_exposure.STRIP_UNLESS_PERSONAL`).

## Routes and settings

| route | class | what |
|---|---|---|
| `GET /api/tsstore` | personal | status (shape below) |
| `GET /api/tsstore/bars/<id>` | personal | stored bars, as `read_bars` |
| `POST /api/tsstore/settings` | — | `{enabled?, budget_gib?, retention_days?, extra?, exclude?, max_securities?, read_hook?, compact_parquet?}`, then answers with the status |
| `POST /api/tsstore/run` | — | wakes the collector now (nothing is fetched in the request) |

Status shape:

- `enabled`, `auto_off`, `collector`, `running`, `lock_error`, `last_error`, `root`;
- `bytes`, `budget_bytes`, `over_budget`;
- `datasets[]`: `id`, `title`, `kind`, `interval_s`, `captured`, `keep_days`, `then`, `into`, `first_day`,
  `last_day`, `bytes`, `files`, `rows`, `open`, `closed`, `superseded`, `dropped`;
- `last_capture` (a `run_log` row) and `last_pass`;
- `gaps: {open, recent[20]}` and `retention_log[20]`;
- `watch: {count, skipped, excluded}`;
- `next: {loop_seconds, <dataset>: {due_now}}`;
- `settings`.

Settings live in kv `settings:tsstore`, the `settings` namespace that ASK never reads. Default: on, 8 GiB, read hook
on, Parquet off.

## When it runs

`app._start_pollers` calls `tsstore.start_poller()`. The collector thread starts two minutes after boot. It never
starts:

- in fixtures mode;
- under `PERSONALBB_PROFILE=test` or `dev`, unless `PERSONALBB_TEST_TSSTORE=1`;
- in a second process on the same store (`tsstore/.lock`).

With the settings switch off, the loop does nothing. The switch is **off by default** (user decision, 2026-11-27): nothing is captured until the user turns collection on in `TSDB` ("Ligar coleta" / "Start collecting") or with `POST /api/tsstore/settings {"enabled": true}`.

## Adding a dataset

1. Add a `Dataset(...)` to `DATASETS`: id, title, kind, columns, capture kind (or `None` for derived),
   `Retention(keep_days, then, into)`, `interval`, sources, `budget_order`.
2. If it is captured by a new kind, add a fetcher to `FETCH` and a branch in `capture_pass` (rows plus the coverage
   the answer vouches for). If it is derived, a retention rule's `into` names it.
3. Changing columns later means raising `schema_version` and only adding columns (readers go by header name).
4. Tests in `test_tsstore.py`; the catalogue registers the dataset on the next open.

## How a future streaming source writes (MetaTrader 5, a websocket)

From its own thread, in batches (say once a minute):

```python
tsstore.append("bars_1m", rows, coverage=[(sec_id, start_ts, end_ts, n_rows)], source="mt5")
```

`rows` are dicts with the dataset's columns (`sec_id` and `ts` required). `coverage` states which spans the stream
holds completely, and gaps are measured against it. Rows of an open day merge into it; rows a closed day lacks make a
new version, and they fill earlier gaps. The source must respect its licence (the MT5 broker feed is personal use)
and is not wired today: MetaTrader 5 is deferred by the user.

## Known limits

- **Early closes are not modelled.** `markethours` has no NYSE half days (day after Thanksgiving, Christmas Eve,
  July 3) and no shortened B3 sessions. On those days the missing afternoon is recorded as a `not_served` gap. That
  is honest, but it is noise: it is a gap in the calendar, not in the data.
- **Calendar holidays not in the calendar.** Bars on a day the calendar thinks is closed are kept, but get no coverage.
  An expected session the exchange did not hold gives a `no_data` or `not_served` gap.
- **Gap reasons are best effort.** They come from the latest attempt and the pass log. A source that failed in the
  morning and recovered later may show up as `not_served`.
- **One file per dataset day.** Reading 1-minute bars of one security decompresses the whole day: about 1.4 MB, tens of
  ms. Reads are capped at 31 days of 1-minute bars.
- **US bars come from Yahoo with pre/post market.** This keeps Tiingo's small free budget for the user. Volumes are
  Yahoo's, not IEX-only.
- **The EOD row goes through `app.h_prices`.** It uses whatever the price path uses (brapi, COTAHIST, Tiingo +
  Finnhub, macroseries), so those sources' quotas apply. It also refreshes `price_bar` as a CHART view would.

## Licence notes on the stored data

Personal archive only; do not redistribute. The PL-2 mirror is the user's own private Supabase project.

- **Yahoo Finance** (B3 without a brapi token, US, YF, FX, commodities): unofficial endpoint, personal use
  (`yahoo.LABEL`: "não oficial, uso pessoal"). Keeping it in a personal archive is the same use; it must not be
  redistributed or published.
- **brapi** (B3 with the user's paid token): the SOURCES licence applies; personal use under the user's plan.
- **Coinbase / Binance** public market data: public endpoints, no redistribution clause was checked here.
- **Tiingo IEX** (only through the EOD price path): Tiingo's terms restrict redistribution; personal use only.
- `sources_inventory` records the collector with export `personal_use`.
