# Reproducible manifests (C12)

What build ran, and what a calculation needs to be recomputed. Audit finding A08, plan row C12. Code:
`sidecar/src/personalbb_worker/manifest.py`. The ALGO side lives in `algo.py` and `lean/runner.py`, snapshots in
`snapshots.py`. Tests: `sidecar/tests/test_manifest.py`, `test_manifest_algo.py`.

## Build id

`manifest.build_info()` returns a record and `manifest.build_id()` returns its id. The id is never null.

| Setup | Source | Id |
|---|---|---|
| Source checkout, or a worktree whose `.git` is a file (`gitdir: …`; refs read from its `commondir`) | `git`: commit from HEAD (loose ref, then `packed-refs`); `dirty` from `git --no-optional-locks status --porcelain -- sidecar/src apps/desktop/src apps/desktop/src-tauri scripts` | `<commit[:12]>`, `<commit[:12]>-dirty`, or `<commit[:12]>-unknown` when git is missing or `git status` fails |
| Installed app | `stamp`: `personalbb_worker\BUILD.json`, written by `scripts/package.ps1` (`schema personalbb.build/1`, `commit`, `dirty`, `version`, `built_at`) | same rule; a stamp without `dirty` gives `-unknown` |
| Neither | `unknown` | `unknown`, with `reason` |

- `dirty` counts untracked files inside the shipped paths, because they change what runs. Untracked noise elsewhere
  in the tree does not count (for example a stray `%SystemDrive%/` folder at the repo root).
- A `BUILD.json` found in a checkout without `.git` is used, but `stamp_in_checkout: true` and `reason` say it may be
  stale.
- `dirty_reason` and `reason` never carry local paths or the user name.
- `code_sha256` hashes the worker's `.py` files (relative path plus content, CRLF read as LF), the native extension
  `_pbbnative*.pyd/.so` and the Python version. It tells two dirty builds apart.
- `manifest.warm()` computes the build record and the code hash in a background thread; the worker calls it at
  startup (`app._start_pollers`).
  `manifest.build_id_nowait()` never blocks: it returns the cached id, or `"pending"` (and starts the warm-up).
  `/api/health` carries it as `build`.
- `package.ps1` writes the stamp as the first step inside the build's `try`. The `finally` removes it on success,
  on failure and on Ctrl+C. `.gitignore` lists the file.

## Execution manifest (`personalbb.manifest/1`)

| Field | Meaning |
|---|---|
| `flow`, `contract` | e.g. `prices` / `prices.v1`; `btst` / null |
| `engine` | `module`, `app_version`, `code_sha256` (ALGO: the engine's own code hash, `engine_version`, `cache_version`) |
| `params` | `path` and `query` of the request (keys starting with `_` are left out); `resolved`, the values the handler resolved (BTST `start`, RISK `since`, PERF `period_start`…); `clock`, the day the calculation took as today, present on every flow whose answer depends on it (TR, TRA, CALC, LEDGER, PERF, PERF stats, RISK, BTST, and DCF / WACC without `asof`) |
| `seed` | ALGO only |
| `inputs` | One entry per thing read: `name`, `rows`, `first`, `last`, `sha256` (and `until` for ALGO) |
| `coverage` | From the contract metadata: `asof`, `stale`, `partial`, `missing_values`, `point_in_time`, `missing_prices`… |
| `complete`, `not_fingerprinted` | `complete: false` when the flow reads something it does not hash; the list names it |
| `result_sha256` | Hash of the answer (rule below) |
| `fingerprint` | Execution fingerprint (rule below) |
| `build`, `computed_at` | Provenance, not part of the fingerprint |

### The exact rules

- **Canonical JSON:** `json.dumps(sort_keys=True, separators=(",", ":"), ensure_ascii=False)`, UTF-8. NaN and ±Inf
  become null. Non-JSON values use `str()`.
- **Input hash:** the input's rows without the volatile keys (`ingested_at`, `computed_at`, `built_at`,
  `fetched_at`, `manifest`, `contract_violation`, `seconds`, `data_seconds`), removed at any depth. A re-fetch of
  the same values keeps the hash. A date series is hashed as `[dates, column1, column2, …]`.
- **`fingerprint`** = SHA-256 of canonical `{schema, flow, contract, engine, params, seed, inputs}`. The same code,
  parameters, clock and data give the same fingerprint on any checkout. The build id is left out.
- **`result_sha256`** = SHA-256 of the canonical answer without the keys `ingested_at`, `computed_at`, `built_at`,
  `fetched_at`, `manifest`, `contract_violation`, `seconds`, `data_seconds`, `metadata`, `stale` and `stale_reason`,
  removed at any depth.
  - `metadata` and the stale flags depend on the age of the data and the fetch state, not on the numbers. They are
    recomputed from the inputs and today.
  - A top-level value of the answer that was itself hashed as an input (the same object, e.g. prices `bars` and
    `dividends`, series `obs`) is replaced by `{"sha256": <that input's sha256>}` before hashing.
- **Guarantee, tested:** the same fingerprint gives the same `result_sha256`, including under a moved clock and a
  corrected history (BTST over seven days, RISK, PERF, TR).
- **Document vs execution:** a snapshot's `sha256` is the integrity of the exported bytes.
  `execution.fingerprint` is what is needed to recompute.
- `manifest.verify(m)` recomputes the fingerprint from the manifest's own content.

### Where manifests come from

- **Contracted GET answers** get `manifest` from `app.Handler._run` (`manifest.attach`, after
  `contracts.respond`).
- **Handlers that know what they read** put a recipe under `manifest` (`personalbb.manifest-recipe/1`: resolved
  params, clock, inputs, not_fingerprinted). `attach` merges it with the contract's own inputs:
  - TR / TRA: the whole record each item was computed from;
  - BTST: asset list, LEDGER weights, every asset series, CDI rates, benchmark;
  - PERF: each holding's closes, CDI rates, benchmark;
  - RISK: holdings, closes as used (USD at PTAX), benchmark, the GARCH params from their kv cache.

  In-process callers (ASK, Excel) see the recipe. The contracts declare `manifest` as an optional envelope field
  (`ExecutionManifestV1` in `contracts.gen.ts`). A recipe or manifest failure never fails the answer: the manifest
  says `complete: false` or carries `error`.
- **What is named but not hashed:**
  - LEDGER and PERF `metrics.mwr`: last prices and the PTAX of each proceed and flow;
  - BTST VALUE / EP: CVM fundamentals; BTST PIT: the CVM registry universe;
  - ALGO: fundamentals, universe membership and option chains, when the run used them.
- **Not manifested (G2 review, 2026-11-10):**
  - the ASK answer itself: the in-process tools (`ask_sql.v1`, `api_get`, `read_panel`) carry the contract, metadata
    and the recipes above, but nothing fingerprints a whole ASK answer, so it is not reproducible from a manifest;
  - routes without a contract: DCFMC, FFLD, XSCR, REG and the other uncontracted functions;
  - snapshots of panels that declare no manifest (CHART comparison series, chart grid, MTF, DES, PERF stats, the PERF
    cell inside PORT): they are stored with `complete: false`.

## ALGO

- **Cache key:** strategy code, parameters, `ENGINE_VERSION`, the engine code hash (`lean/` without the strategy
  library, `perfstats.py`, `algo.py`) and the day. `seed=0` and an omitted seed are the same key.
- **What a result records:**
  - `consumed_until`: the last session the run processed;
  - `hash_until`: the run's explicit end (the `end` parameter or the strategy's `set_end_date`), or null for an
    open-ended run;
  - for every series the provider loaded, the SHA-256 of its bars up to `hash_until` (every bar when null);
  - the ids that failed to load.
- **On a cache hit**, the job thread takes a per-key lock and a run slot, reloads each input through the same path
  and compares the hashes.
  - A same-day reimport or correction up to that session makes it run again. `job.cache_invalidated` says why.
  - A bar after a fixed end does not, e.g. brapi refreshing today's bar for a strategy that ended earlier.
  - An open-ended run hashes every bar, so a newly imported bar (or a refreshed today's bar) runs it again.
  - Two simultaneous requests for an invalidated result run it once; the second gets the first one's result.
- **Cancelling** at any point (queued, waiting, checking the cache) ends the job with `status: "error"`,
  `error: "cancelado / cancelled"`.
- **Determinism:** the seed seeds `random` and np.random for the run (the caller's state is restored). The child
  process runs with `PYTHONHASHSEED=0`. Removed universe members are liquidated in sorted order.

## Snapshots

- **Explicit declaration.** A panel declares the manifest(s) of the answer(s) its exported table comes from:
  `v.setExport(fn, { manifests: [d.manifest] })`, where `d` is the contracted answer it rendered.
  - `apiContract` only returns the body; nothing is recorded behind the panel's back.
  - The panel's SNAP menu sends exactly what the exporter declared (`api.exportManifests` keeps real
    `personalbb.manifest/1` objects only).
- **Declared today:**
  - CHART: the main series only, not the comparison;
  - SERIES, CALC, TRA, PERF, RISK, HP, SEAS;
  - FIN: one statement, or BPA + BPP for the balance sheet;
  - PORT and LEDGER: the ledger answer only, not PORT's PERF cell;
  - WACC and DCF: set together with each render, so a table and its manifest always come from the same answer.
  - Panels that mix contracted and uncontracted data (MTF intraday, the chart grid) declare none.
- **The snapshot document** gains `build` (the id), `build_info`, and:
  - `execution`: one manifest;
  - `executions`: a list, when the table comes from several answers (at most 20);
  - each one is checked against its fingerprint on save (a mismatch or NaN gives a clear 400);
  - when the exporter declared none, a minimal manifest with `complete: false`.
- `GET /api/snapshots/<id>/verify` returns `ok` (the bytes), plus `execution.ok` or `executions[i].ok` (each
  manifest's own fingerprint). SNAP shows the whole build id (with `-dirty`) and each execution fingerprint.
- Tests: `apps/desktop/tests/manifests.test.ts` and `sidecar/tests/test_manifest.py` (`SnapshotTest`).

## Read-only mode (C11)

Nothing here writes. Build info reads files and runs `git status --no-optional-locks`, the ledger revision is a
SELECT, and the GARCH params are a kv read. Manifests are computed when the database is open read-only (tested).
