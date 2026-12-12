# LAB: the research lab (LAB 01 to LAB 28)

`LAB` opens 28 local studies. They come from the 28 proposals of the terminal survey of 2026-12
(`outputs/mapa-terminais/Relatorio.html`, outside the repository). Each study is a pure calculation over an input the
user supplies (form, CSV, JSON, or an import from the terminal's own data). A study can be saved as a version.

Every study opens with an invented example, marked "Exemplo sintético". A version saved from the example keeps that
mark (`synthetic = 1`).

## What a study is

A tool is an entry of a `TOOLS` dictionary: `{title, description, example, run}`. `run(input: dict) -> dict` reads
nothing but its argument: no network, no database, no clock. Wrong input raises `ValueError` with a pt-BR message.
The result is finite JSON.

| Module | Tools |
|---|---|
| `lab_core.py` | 01 historical universe, 02 observation audit, 03 experiments and reserved sample, 06 blind study, 08 forecast calibration |
| `lab_equity*.py` | 05 management targets, 09 paired revisions, 12 peers and style change, 14 operating bridge and implied price, 16 covenant headroom, 20 mergers and tender offers, 21 offering and IPO cohorts, 22 credit return attribution |
| `lab_market*.py` | 10 book and tape replay, 11 execution and opportunity cost, 18 capacity, turnover and borrow, 24 basis, funding and collateral, 26 size and uncertainty of the edge, 27 volatility filter and forecasts |
| `lab_data*.py` | 04 incremental value of signals, 07 cargo corridors, 13 decision attribution, 15 shocks on physical assets, 17 Copom lab, 19 simultaneous fund redemption, 23 production by stake in force, 28 custody reconciliation |
| `lab_apps.py` | 25 tested panel builder |

## The route

`POST /api/lab {action, tool, input, project, ...}` (`lab.py`). `GET /api/lab` answers the catalogue only.

| action | What it does |
|---|---|
| `catalog` | The 28 tools: id, title, description, example |
| `run` | `tools[tool].run(input)`. With `save: true` (always for LAB 03) the input, the result and the code hash become a version of `project`. `synthetic: true` marks a version made from the example |
| `import` | An input pre-filled from the terminal's data (table below). Stores nothing |
| `history`, `open {id}` | The last 100 versions of a tool (`before` pages back); one version, with its content checked against its SHA-256 |
| `holdout {id}` | LAB 03: runs the reserved sample of a frozen attempt and records the opening |
| `draw`, `reveal {id, answer}`, `review {id, issue}` | LAB 06: a case not due for review, without project or title; the answer scored against the outcome; the error class (`dado`, `modelo`, `execução`, `acaso`, `acerto`) and the next review (2 days, 14 after `acerto`) |
| `snapshot` | A frozen universe for pql (below) |
| `capture` | LAB 10: one reading of book and tape, on a click |
| `generate`, `check`, `publish` | LAB 25: a draft from a typed request (one model call, feature `lab_designer`, only with `consent: true`); the draft's tests and the terminal's current values; a new AIP, only with `confirm: true` and the fingerprint `check` returned |

Imports (`lab.load_source`): 01 from MEMB (today's B3 composition, valid for that day only) or a liquidity basket
from imported COTAHIST (`basis: reconstructed`, index `B3`); 02 and 06 from prices; 04 from ALTD; 05 and 16 from a
document already cached by DOCV or TRNS; 07 from the ANTT SIADE file of 2026; 09 from EST; 17 from the Copom
statements; 19 from FHLD; 23 from ANP; 28 from the LEDGER, read-only and only with `confirm_ledger: true`.

## Versions

`STATE_DIR/lab.sqlite`, a file of its own in the state folder, so the daily backup copies it.

- `lab_blob(hash, data)`: content stored once per SHA-256 (canonical JSON, zlib). One input or result is at most 32 MiB.
- `lab_run(id, tool, project, created, kind, parent, code_sha, input_sha, result_sha, synthetic)`. `kind` is `run`,
  `holdout`, `answer` or `review`; `parent` links an opening to its attempt and an answer or review to its case.
- `code_sha` covers the lab's own modules (`lab*.py`), the native extension and the Python version. A frozen LAB 03
  attempt can be opened after a worker update that left the lab alone; after a change to the lab the answer is
  "Congele novamente com o código atual".
- An uploaded PDF (LAB 28) is not stored: the version keeps the SHA-256 of the upload.

Privacy: the route is `never` for the assistant (`ai_exposure.ROUTES`) and the assistant's SQL opens
`personalbb.sqlite` only. A saved LAB 28 version contains the ledger rows the user imported.

## LAB 03: the family of an experiment

A project is a family. Each `run` is recorded, also the abandoned ones, and the answer carries
`counts {run, holdout}` for the family. `run` evaluates only the periods before `holdout_from`. The reserved sample is
reached only through `holdout {id}` of a frozen attempt, and each opening is a permanent row. The interval is a
circular moving-block bootstrap (500 draws, seeded), so identical inputs give identical results.

From a notebook: `pq.lab("03", input, project="...")` counts in the same family (the input gets `origin: PBQuant`),
and `pq.open_holdout(version)` records an opening.

## Historical universes in pql

```python
u = pq.univ.members("IBOV", asof="2024-06-28", basis="custom", version=12, observations=13)
pq.execute(pql.Request(u, [pq.data.index_weight(), pq.data.px_last()]))
```

- `version` is a saved LAB 01 version. Its date, index and basis must be the ones asked. `basis="official"` always
  needs a version: today's composition is never used for a past date. `basis="reconstructed"` without a version
  rebuilds the liquidity basket from imported COTAHIST.
- A basket that is not the whole official file is named apart: `IBOV · personalizado`,
  `B3 · reconstruído por liquidez`.
- `observations` is a saved LAB 02 version whose cutoff is not after the universe date. Items are answered only from
  its rows: no current route is called, also inside `filter(...)`. A value whose sources disagree, or with mixed
  units, is an error for that id, never a silent pick. A range that ends after the snapshot is refused.
- A frozen universe cannot be combined with a current one, or with another snapshot.

LAB 02 keeps the fingerprint of what was known at the cutoff: rows captured or published later are counted
(`after_cutoff`, `unknown_at_cutoff`, `future_periods`) and flagged on the row they revise
(`revisão posterior ao corte, não usada`), and they do not change the fingerprint.

## Limits

- The studies calculate over data the user brings. Where the survey asked for a feed that the terminal does not have,
  the input is typed or imported from a file: official historical index compositions (01), ANTAQ and Comex Stat (07),
  analyst-level estimates (09), historical ticks (10, 11), regulatory registers of physical assets (15), intraday B3
  quotes around Copom (17), historical stake records (23).
- LAB 07 imports the SIADE file of 2026 only; other years are pasted.
- LAB 22 rebuilds cash flows for fixed-rate bonds only.
- LAB 25 knows six fields (`close`, `high`, `low`, `volume`, `volatility`, `dividend`).
- LAB 26 and 27 are pure Python (about 2.5 s and 2.8 s at the input limits); neither has a native twin yet.

## Tests

`sidecar/tests/test_lab.py` (store, actions, LAB 01, 02, 03, 06, 08, 25, pql snapshots), `test_lab_equity*.py`,
`test_lab_market*.py`, `test_lab_data*.py`, `apps/desktop/tests/lab-market.test.ts`.
