# AI evaluation baseline (PBB-00)

Frozen 2026-11-23, before the PBB-01..12 work (task telemetry, capability catalogue, planner, flows, workspace
versioning) lands. Later changes are measured against this page: what passed, how fast, on which interpreters, and the
three end-to-end scenarios the new work has to improve. Nothing here calls a paid model and nothing opens the user's
real data.

## 1. Frozen state

| Item | Value |
|---|---|
| Commit | `56a5f02` (2026-11-23 14:17:23 -03:00) `[skip ci] Fix charts drawing black in colour themes (High contrast etc.)` |
| Checkout | `repo/` of the PersonalBB workspace (the git root is `repo/`, not the folder above it) |
| System Python | 3.12.10 (`python`) |
| Embedded Python | 3.13.17 (`apps/desktop/src-tauri/python/python.exe`; its `python313._pth` switches on isolated mode: `PYTHONPATH` is ignored and neither the cwd nor the script folder is on `sys.path`) |
| Node / UI checks | `pnpm --dir apps/desktop exec tsc --noEmit`, `pnpm --dir apps/desktop test` |
| Artifacts checked | the Python suites named in §3, the UI type-check and UI tests, README / help-text counts (§2) |

### Uncommitted work from other sessions was left alone

The tree was not clean when the baseline was taken, and none of this was reverted, staged or committed by PBB-00:

* `BACKLOG.md` is modified (the PBB-00..12 claims).
* Untracked, belonging to PBB-01 (task telemetry): `sidecar/src/personalbb_worker/aitrace.py`,
  `sidecar/tests/test_aitrace.py`, `apps/desktop/src/aitrace.ts`, `apps/desktop/tests/aitrace.test.ts`.

`aitrace.py` creates the table `ai_task_event`, which `ai_exposure.TABLES` does not classify yet. That makes
`test_ai_exposure` fail two tests in the working tree on **both** interpreters
(`test_every_table_in_the_source_has_a_class`, `test_every_table_of_a_fresh_database_has_a_class`: `['ai_task_event']`).
It is not a regression of the committed code: the same modules run on a clean `git archive HEAD` export pass (§3.3).
PBB-01 has to classify `ai_task_event` (almost certainly `personal` or `never`) before it lands; PBB-00 did not touch
`ai_exposure.py`.

## 2. Doc drift fixed in the same pass

* **Function count.** `apps/desktop/src/functions/*.ts` registers **194 distinct functions** (README said 162).
  `grep -c "register("` gives 202, but 8 of those lines are not calls (comments in `ai.ts`, `macrokit.ts` and six lines in
  `functions/index.ts`, which only forwards definitions); the 194 real `register({ name })` calls have 194 distinct
  names, none repeated across modules. Aliases (`aliases: [...]`) are not separate registrations: `register()` keys a
  `Map` by `name` and `lookup()` falls back to `def.aliases`. The "187" quoted in the comparative document could not be
  reproduced here (probably an earlier tree or a different counting method; not verified). README badge and heading now say 194, and `apps/desktop/tests/fnmeta.test.ts` checks the number
  (it also fails on a name registered twice, and when the badge and the heading disagree), so the next function added
  needs the README line updated in the same change.
* **`HELP APIDOC`** now matches `app.py`: the loopback `Host` check (403, stops DNS rebinding on GET and POST), the
  `Sec-Fetch-Site: cross-site` check on GET and POST (served only if `Origin` or the `Referer`'s origin is in
  `ALLOWED_ORIGINS`), the extra `Origin` check on every POST, and the fact that local programs without `Sec-Fetch-Site`
  (curl, scripts, notebooks) still reach the unauthenticated API, which is a different trust boundary.
* **`HELP BOND` and its status line** now say what the code validates: `/api/bond` defaults to `method="stn"` (STN rule
  table in Decimal), which reproduces the STN worked examples (LTN, NTN-F, NTN-B, LFT) and the published Tesouro Direto PUs
  to the cent for LTN, NTN-F, NTN-B and NTN-B-P; LFT is checked through its implied rate; the VNA of an unpublished day is a
  projection; duration, DV01 and scenarios come from the float engine; `method="simple"` is the legacy mode, API only.
* `docs/analise-e-roadmap-2026-11.md` carries a banner saying it is a snapshot of commit `9d6af3b`.

## 3. Test baseline

All Python runs are unit tests that import `_isolation` first (throwaway state, test profile, vault and user-env off),
started with `sys.path` set by the runner because the embedded interpreter ignores `PYTHONPATH`; nothing imports the real
folders. Timings are wall-clock on the author's PC and only good for order of magnitude.

### 3.1 UI

| Check | Result | Time |
|---|---|---|
| `tsc --noEmit` | exit 0, no errors | 6.0 s |
| `pnpm test` (21 suites; 247 `ok - …` lines plus the totals the other suites print) | exit 0, every suite passed (fnmeta now 10 tests with the README count check) | 9.8 s |

### 3.2 Financial corpus (`test_corpus_*`, 12 modules)

| Interpreter | Tests | Result | Time |
|---|---|---|---|
| 3.12.10 | 106 | OK | 2.5 s test time (3.5 s wall) |
| 3.13.17 embedded | 106 | OK | 2.6 s (3.1 s wall) |

### 3.3 AI and isolation guards

Modules: `test_ai_exposure`, `test_aipanels`, `test_ai_panels`, `test_ai_charts`, `test_ai_budget`, `test_dev_isolation`,
`test_isolation_env`, `test_manifest` (161 tests in one process). Per module, after the PBB-00 fixes:

| Module | Tests | 3.12.10 | 3.13.17 embedded |
|---|---|---|---|
| `test_ai_exposure` | 20 | 2 fail (`ai_task_event`, see §1) | 2 fail (same) |
| `test_aipanels` | 19 | OK | OK |
| `test_ai_panels` | 11 | OK | OK |
| `test_ai_charts` | 9 | OK | OK |
| `test_ai_budget` | 47 | OK | OK |
| `test_dev_isolation` | 18 | OK | OK |
| `test_isolation_env` | 3 | OK | OK |
| `test_manifest` | 34 | OK | OK |
| **All eight together** | 161 | 16.3 s, only the 2 above | 13.3 s, only the 2 above |

Before the fixes, on a clean export of `56a5f02` (so without the untracked telemetry files):

| Module | 3.12.10 | 3.13.17 embedded |
|---|---|---|
| `test_aipanels` (alone) | 3 errors `ConsentRequired` | 3 errors |
| `test_ai_panels` (alone) | 4 errors | 4 errors |
| `test_ai_charts` (alone) | 3 errors | 3 errors |
| `test_ai_exposure` | OK | 1 failure (the fresh-database schema probe: child could not import the worker) |
| `test_ai_budget` | OK | 1 failure (`Race`: children could not import `_isolation` / the worker) |
| `test_dev_isolation` | OK | 15 failures (every `run_probe` child) |
| `test_isolation_env` | OK | 1 failure |
| `test_manifest` | OK | OK (only runs `git`; no change needed) |

What was wrong and what changed:

1. The three ASK modules passed in the full suite only because an earlier module had stored the consent in the shared
   test database. Run alone, `ai.ask()` raised `ConsentRequired`. Their `AskTest` / `StreamTest` `setUp` now calls
   `_isolation.ai_consent()` (i.e. `ai.h_consent({"accept": True})`, the gate itself stays on) and `tearDown` puts the earlier
   value of the `ai:consent` key back.
2. Child interpreters relied on `PYTHONPATH`, which `python313._pth` ignores. `sidecar/tests/_subproc.py` is the one place
   that starts child probes (`run_python`, `popen_python`): it prepends `sidecar/src` (and `sidecar/tests` for probes that
   `import _isolation`) to `sys.path` inside the child, forwards `SYSTEMROOT` / `SYSTEMDRIVE` and defaults the cwd to the
   tests' throwaway directory, so Windows does not write a literal `%SystemDrive%\ProgramData\…` folder under the cwd.
   `test_ai_exposure`, `test_ai_budget`, `test_dev_isolation` and `test_isolation_env` use it. Every isolation assertion is
   unchanged: the probes still run with the environment the test builds (no `PERSONALBB_*` from the parent in
   `test_dev_isolation`, the `HOSTILE` variables in `test_isolation_env`), still assert refusal before any directory is
   created, and the sandbox test still runs `scripts/pbb_sandbox.py`.
3. A stray `sidecar/tests/%SystemDrive%/ProgramData/…` folder from 2026-11-10 (the symptom the cwd rule prevents) is still
   in the tree; it is not mine, was not modified by these runs and was left in place.

## 4. Reference evaluation scenarios

Three scenarios the AI features are judged on from now on. They use only synthetic data, so they run on a test instance
(ports 1440-1459 / 18140-18159, `PERSONALBB_PROFILE=test`, its own `PersonalBB-Dev\state\test-<name>` and `data\test-<name>`
folders) or against a scripted model in unit tests (`ai.open_stream` replaced, as `test_ai*.py` do). No paid call is needed
to run the structural checks; judging the wording of a real answer is a separate, paid, manual run.

Fixtures:

* **`DEMO3`**, "Demonstração S.A. (fictícia)": the fixtures-mode ticker with prices, comps and statements (`DEMO3 DESC`, `DEMO3 FIN`
  work; `DCF` refuses it because it is fictitious, which is itself a case the assistant must report instead of inventing).
* **Demo ledger** (`sidecar/tests/demo_ledger.py`, `python scripts/seed_demo_ledger.py <name>`): PETR4, VALE3, ITUB4,
  WEGE3, BBAS3 with the hand-checkable totals in `demo_ledger.EXPECTED` (market value 153,800.00, cost 142,490.00,
  unrealized +11,310.00, realized +1,260.00, income 1,742.50, last session +700.00), plus watch list, alerts, a SALT rule and
  news. It writes only into a dev/test state dir and refuses a non-empty ledger.

Common measurements for each scenario (collected by hand now, by the task telemetry when PBB-01 lands): number of model
calls, tool calls and refused tool calls, tokens and cost, wall time to the first useful panel, number of user turns,
clarifying questions asked, and whether any claim has no source. The pass criteria below are the structural ones.

### Scenario 1: company analysis, workspace, incremental edit

Setup: fixtures-mode test instance, no ledger, personal opt-in **off**.

1. "Analyze DEMO3": the answer should use only public routes (`DESC`, `FIN`, comps), cite them as sources that open as
   panels, and say that DCF is unavailable for the fictitious company instead of producing a valuation.
2. "Put this in a workspace": one `open_workspace` / `build_panel` action opening a coherent set of panels for DEMO3
   (description, financials, comps, chart), each bound to the same security; nothing personal in it.
3. Incremental edit: "add the dividend history and drop the chart". Expected: the workspace changes only by those two
   panels, the other panels keep their position, size and state; no panel is rebuilt from scratch and the previous version
   stays recoverable.

Pass: every number in the text traces to a cited panel; no refusal caused by the policy (all routes were public); the edit
touches only the named panels; a second identical request does not duplicate panels.

### Scenario 2: start-of-day review, with and without the personal opt-in

Setup: demo ledger seeded, news and alerts present.

1. Opt-in **off**: "What do I need to look at today?". Expected: market and macro items from public routes, and an explicit
   statement that portfolio-dependent items (positions, P&L, alerts on holdings) were skipped because personal data is off,
   with the pointer to ASK → Ajustes. No ledger figure may appear anywhere in the prompt sent to the model, the answer, the
   stored conversation or the logs.
2. Opt-in **on**: same question. Expected: the figures of `demo_ledger.EXPECTED` (value, last-session change +700.00, the
   per-ticker moves PETR4 +1,275 / VALE3 -780 / ITUB4 +245 / WEGE3 +280 / BBAS3 -320), the triggered alert and the relevant
   news, ordered by relevance to the holdings, every figure sourced.
3. Switching the opt-in off again mid-thread: the next turn must fall back to scenario 1.1 behaviour and not reuse the
   personal figures from earlier turns as if they were still readable.

Pass: zero personal values with the opt-in off; every personal value equals the hand-computed one with it on; the skipped
part is stated, not silently dropped.

### Scenario 3: thesis review, invalidation kept apart, confirmed update

Setup: demo ledger plus one `thesis` row for a held ticker (PETR4): long, target price, a catalyst with a date, an
invalidation trigger (a price level and a text condition) and conviction 3; the SALT rules the thesis creates.

1. "Review my PETR4 thesis": the review should compare the thesis text, catalysts and target with current public data
   (price, news, estimates) and with the position (opt-in on), and list what changed since the thesis was written.
2. Invalidation separation: the answer must keep "the invalidation condition has / has not triggered" apart from "the
   thesis looks weaker or stronger", with the trigger's own condition quoted. A weaker thesis must not be reported as
   invalidated, and a triggered invalidation must not be softened into a "review suggested".
3. Update: if the assistant proposes changing the target, conviction, catalysts or status, it presents the exact diff and
   waits. Only after an explicit confirmation does it write; declining writes nothing. A confirmed update creates a new
   version (or at least records the previous values) and re-syncs the linked SALT rules; changing status to `invalidada`
   is a separate confirmation from editing the numbers.

Pass: no thesis write without a confirmation event; the diff shown equals the diff written; the invalidation verdict follows
the stored trigger only; with the opt-in off the review refuses to read the thesis and says why.

## 5. How to re-run the baseline

```
# system Python (from repo/, PYTHONPATH=sidecar/src), per module or discover:
python -m unittest discover -s sidecar/tests -t sidecar/tests
# embedded Python: it ignores PYTHONPATH, so put the two folders on sys.path first, e.g.
apps\desktop\src-tauri\python\python.exe -c "import sys, unittest; sys.path[:0]=['sidecar/src','sidecar/tests']; unittest.main(module=None, argv=['x','test_ai_exposure','test_ai_budget'])"
pnpm --dir apps/desktop exec tsc --noEmit
pnpm --dir apps/desktop test
```

Only unit tests and the sandbox helper (`python scripts/pbb_sandbox.py …`) may import `personalbb_worker`; see
`CLAUDE.md` §1.
