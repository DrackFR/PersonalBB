# Running the tests

Decision of 2026-12-03: the Python suite (`sidecar/tests`, plain `unittest.TestCase` classes) runs on **pytest** with
**pytest-xdist**, one process per core. The whole gate (`wt.ps1 verify`) takes about 1.5–2 min instead of about 11.
The tests are still stdlib unittest: `python -m unittest discover -s sidecar/tests -t sidecar/tests` (with
`PYTHONPATH=sidecar/src`) keeps working and needs nothing installed.

## One-time setup (each developer Python)

```
python -m pip install --user --require-hashes --only-binary=:all: -r scripts\requirements-dev.txt
```

pytest, pytest-xdist, pytest-testmon and coverage, plus their dependencies, pinned and hash-checked. These are dev
tools: never shipped, never imported by the worker (`docs/dependencies.md`). Without them, `verify` falls back to the
old serial run and prints this command.

## Commands

| Command | What it runs | When |
|---|---|---|
| `wt.ps1 verify` | Full Python suite in parallel, plus `tsc --noEmit` and the UI tests **at the same time** (UI test files 8 at a time, `scripts/ui-tests-parallel.mjs`) | the gate: `land` and `pre-push` run it |
| `wt.ps1 test` | Only the tests affected by your edits since the last `test` run (pytest-testmon), earlier failures first, in parallel | while editing |
| `wt.ps1 test ledger` | `tests/test_ledger.py` | one module |
| `wt.ps1 test -All` | Whole Python suite, earlier failures first | before `verify`, Python only |
| `wt.ps1 test -Py '-k fx -x'` | Any pytest arguments added to the above | ad hoc |

In `sidecar\` you can also call pytest directly: `python -m pytest -n auto tests/test_fx.py`, `python -m pytest --lf`
(last failed), `python -m pytest --durations=20`. The settings are in `sidecar/pytest.ini`.

The first `wt.ps1 test` in a checkout runs everything while it records which code each test touches (in
`sidecar/.testmondata`, git-ignored). After that it runs only the tests that touch what you changed.

`land` now runs `verify` from the **rebased** copy of `wt.ps1`, so a change to the gate on `main` applies to every
branch the next time it lands.

## Isolation in parallel

Each xdist worker is its own process with its own `_isolation` temp dir (state, data, packs). `sidecar/tests/conftest.py`
imports `_isolation` in every worker before any test module, and keeps the controller process out of it (so the workers
never share one sqlite dir). The rules of CLAUDE.md section 1 still apply: every test module imports `_isolation`
before anything that is not stdlib, and `test_isolation_env` fails when one does not.

pytest does not run `unittest.addModuleCleanup` callbacks by itself; `conftest.py` does, after each module, so a patch
started in `setUpModule` is stopped as it is under `python -m unittest`.

## Order-dependent tests

A worker runs whole test modules (`--dist loadfile`), but only a share of them, not all of them in alphabetical order. A test that only passed because an earlier
module left something in the shared test database (consent, a cache row, a price bar), or that breaks because one did,
now fails some of the time. When a test fails in the parallel run, `verify` runs the failed tests again alone in one
serial process:

- they fail again: a real failure, and the gate fails;
- they pass: the gate passes with a **WARNING** naming them. They are order-dependent: fix them.

How to fix one: give the test (or its `setUp`) the state it needs and clear the rows it reads, instead of relying on
what ran before. Look rows up by the id your test created, not "the newest" (other modules write too). Stop patches with
`addCleanup` (a failing `setUp` never reaches `tearDown`). Pick ids nobody else uses. To reproduce:
`python -m pytest tests/test_other.py tests/test_yours.py` (in `sidecar\`) runs the two in that order in one process.

## Slow tests

`verify` prints the slowest tests (over 2 s). The parallel run cannot finish before its slowest single test, so a test
over ~20 s sets the floor for everyone. Keep inputs as small as the case needs; precompile regexes used in loops; give
test HTTP servers `poll_interval=0.05`; wait on an event instead of `time.sleep`.
