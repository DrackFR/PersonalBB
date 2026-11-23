# Pilot protocol — local, opt-in evaluation (PBB-21..22)

Protocolo de piloto local e voluntário / Local, voluntary pilot protocol. Tool: `scripts/pilot_report.py` (Python
stdlib only, no network, no dependency). Tests: `sidecar/tests/test_pilot_report.py`. Source of the data: the task
telemetry of `sidecar/src/personalbb_worker/aitrace.py` (content-free by construction: phases, identifiers, small
integers, latencies).

## 1. Privacy and no-outreach policy / Privacidade e sem divulgação

* **Voluntary and manual.** A pilot participant turns this on by exporting a file themselves. Nothing is uploaded
  automatically, there is no background sync, no telemetry endpoint, no account lookup. The report script makes no
  network call and reads only the paths given with `--input`.
* **No outreach from the project tooling.** No agent, script or CI job sends invitations, e-mails, DMs or issues to
  anyone. Finding participants and asking for their files is a human decision made outside this repository.
* **Inspect before sharing / Inspecione antes de compartilhar.** The participant opens `personalbb-telemetry.json` in a
  text editor first (ASK → Ajustes → *Telemetria local* → *Exportar JSON*, or `GET /api/ai/telemetry/export`). It holds
  event rows only: `run_id`, timestamps, `phase`, a short `flow` / `status` / `error_code` identifier, tool route
  names, three latencies, two costs and a whitelisted `meta` of small integers / enum words. It must **not** hold
  prompts, answers, tickers, keys, e-mail addresses or paths. If it does, do not send it; report it as a bug (§6).
* **Strict gate.** `pilot_report.py --strict` re-checks every event against the aitrace rules. Any violation (unknown key,
  free text, ticker such as `PETR4`, key such as `sk-…` or `ANTHROPIC_API_KEY`, e-mail, user path, out-of-range number)
  makes it exit 3, print which *fields and kinds* failed (never the value) and write **no** report.
* **Aggregates only.** The report has no file names, paths, run ids or event values, so it is the only artefact a
  participant may choose to share. Deleting the local telemetry at any time: ASK → Ajustes → Telemetria local → Apagar.
* **The real data folder** (`%LOCALAPPDATA%\PersonalBB`) is never scanned; the script refuses inputs inside it. Export
  the JSON from the app, save it elsewhere (e.g. Downloads), and point `--input` at that copy.

## 2. Setup and data collection / Preparação e coleta

1. Participant uses PersonalBB normally for the pilot window (one week per cycle, §5).
2. At the end of the window: ASK → Ajustes → Telemetria local → **Exportar JSON** → saves `personalbb-telemetry.json`.
   One export per participant per week; overlapping exports are fine (identical events across files are counted once).
3. Participant reads the file (§1), then runs the report on their own machine:
   ```
   python scripts/pilot_report.py --strict --input personalbb-telemetry.json
   python scripts/pilot_report.py --strict --format json --input exports/ --output pilot-week-1.json
   ```
   `--input` takes files and folders (a folder = its `*.json`, not recursive). Several files are merged and deduplicated.
   `--format md` (default) is for reading, `--format json` for comparing weeks. Exit codes: `0` ok, `2` unreadable or
   invalid input, `3` privacy violation under `--strict`.
4. The participant decides whether to share the **report** (not the export). Sharing is a plain manual copy of the file
   or of the Markdown text; the tooling does not do it.

## 3. What the report measures / O que o relatório mede

| Block | Definition |
|---|---|
| Inputs | files, events read / duplicate / valid / dropped, distinct `run_id` |
| Task outcome | per run with a `task_start`, `task_finish`, `error` or `cancel`; exclusive, in this order: **cancelled** (`cancel` phase, `meta.cancelled`, status `cancelled`) → **error** (`error` phase, or a `task_finish` with status `error`) → **partial** (`task_finish` with `meta.partial`) → **completed** (`task_finish`) → **incomplete** (started, no end). Rates use task runs as denominator, overall and per `flow` |
| Latency | `data_ms`, `model_ms`, `render_ms`: n, p50, p95 over events (linear interpolation, same as `aitrace.summary`) |
| Onboarding | `onboarding_step` events by step 1/2/3, `onboarding_done`, `onboarding_dismissed`, completion = done ÷ (done + dismissed); mode `auto` = public/demo data, `manual` = own keys |
| Workspace | create / edit / restore / undo counts; **conflict rate** = events with `meta.conflict` ÷ all workspace events; **undo (restore) recovery rate** = undo (restore) events without a conflict ÷ all undo (restore) events |
| Portfolio opt-in | runs where `meta.allow_portfolio_used` is true, and their share of all runs |
| Top lists | top 10 `flow` (runs), `tools` (runs), `error_code` (events) |
| Cost | sums of `cost_provider` and `cost_estimated` |
| Privacy | violation counts by kind and by field |

## 4. Success metrics and Go / No-Go thresholds

The script evaluates these gates itself (`gates` in the JSON, *Go / No-Go gates* in the Markdown). Rate gates are
`insufficient_data` below **20 task runs** (onboarding: below 5 closed flows); latency and workspace gates need at least
one sample.

| Gate | Threshold | Mandatory |
|---|---|---|
| Task completion rate (completed ÷ task runs, partial **not** counted as completed) | ≥ 80 % | yes |
| Task error rate | ≤ 10 % | yes |
| `render_ms` p95 | ≤ 2 000 ms | no |
| `data_ms` p95 | ≤ 5 000 ms | no |
| Workspace conflict rate | ≤ 10 % | no |
| Undo recovery rate | ≥ 95 % | no |
| Onboarding completion rate | ≥ 60 % | no |
| Privacy violations | **0** | yes |

Verdict: **go** = no failed gate and every mandatory gate has data; **no-go** = at least one failed gate;
**insufficient-data** = nothing failed but a mandatory gate lacks data (extend the window). Cancellation and partial
rates are watched, not gated: a rising cancel rate with flat latency usually means the plan or the answer was not what
the participant wanted. `model_ms` and cost are reported for context (they depend on the provider and the user's plan).

A single privacy violation is an automatic **no-go** regardless of every other number.

## 5. Checklists and cadence

### Before the pilot / Antes
- [ ] `python -m unittest discover -s sidecar/tests -t sidecar/tests` green on system Python and the bundled one.
- [ ] `test_pilot_report` green; `test_aitrace` green (the script's copy of the aitrace rules is checked against the
      worker by `ContractTests`).
- [ ] Participant knows what is collected (§1), that it is optional, how to export, inspect, run the report and clear.
- [ ] Participant has a recent backup (`docs/recovery.md`); the pilot never needs the real data folder to be read.
- [ ] A dry run on the maintainer's own export: `--strict` exits 0.
- [ ] Baseline numbers recorded for comparison (`docs/ai-eval-baseline.md`).

### Weekly review / Revisão semanal (30 min)
1. Collect the reports (JSON) the participants chose to share; never request raw exports.
2. Compare with the previous week: completion, error, p95 latencies, conflicts, undo recovery, onboarding.
3. Open the top error codes and the flows with the lowest completion; file one backlog item per cause.
4. Check the privacy section is 0 in every report; anything else → §6 immediately.
5. Decide: continue unchanged / fix and continue / stop (§6). Write the decision and the three numbers that drove it in
   `BACKLOG.md`.

### Stop and rollback / Parar e reverter
Stop the pilot (participants stop exporting; nothing needs to be uninstalled) when any of these holds:
- any privacy violation, in any export, at any time (stop sharing that export, delete it, fix the cause, add a test);
- completion rate < 60 % or error rate > 25 % in two consecutive weeks;
- `render_ms` p95 > 4 000 ms or `data_ms` p95 > 10 000 ms in two consecutive weeks;
- a participant asks to leave: delete their files and reports, no questions asked;
- an unexplained crash, lost workspace or damaged database linked to a pilot build (`docs/recovery.md` first).

Rollback is local: participants return to the previous installer, clear telemetry (ASK → Ajustes → Telemetria local →
Apagar) and keep their own data. Re-start only after the cause is fixed and `test_pilot_report` / `test_aitrace` cover it.

## 6. If the gate fails / Se o gate falhar

`pilot_report.py --strict` printed `PRIVACY GATE FAILED`: the summary lists kinds (`forbidden_key`, `free_text`,
`ticker`, `secret`, `email`, `path`, `invalid_value`, `invalid_event`) and fields (`prompt`, `meta.tickers`, `flow`…).
Do not paste the offending file anywhere. Find the emitter (`apps/desktop/src/aitrace.ts` whitelists keys and enum
words; `aitrace.py` sanitises again on write), fix it, add a regression test in `test_aitrace`, and re-export. Without
`--strict` the script strips the offending fields and still counts them (warning on stderr), which is for diagnosing
only: **never share an export that failed the strict gate.**
