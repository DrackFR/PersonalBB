# AI watchers (AF-5.4): filing digests and scheduled runs

Contract between the worker and the UI, written by the lead of session "ai-first" on 2026-11-16. Watchers are the
first AI feature that works **without a click**: while the app is open, the worker reads what arrives for the names
the user follows and runs what the user scheduled, and leaves the result in an inbox.

Because nothing here waits for the user to press Enter, it has its own gates:

- **Background consent.** Separate from the consent of AF-5.0 (which is still required): the user turns
  "Background AI" on after reading what will be sent by itself — the metadata and text of new filings of the
  companies in the alerts watch list, and whatever each schedule the user creates sends (a report's or a workflow's
  data calls). Stored as kv `ai:consent_background = {version, at}`; turning the switch off withdraws it.
- **Its own money.** Every call is made with `feature_class="background"` (AF-5.0): refused unless
  `background_enabled`, capped by `background_usd` per day inside the daily ceiling. A scheduled report also runs
  inside `ai.Run(report_usd)`. When the allowance is used up the watcher stops for the day and says so once in the
  inbox.
- **Only while the app is open.** There is no cloud side. A schedule missed while the app was closed runs once at
  the next start (not once per missed slot), and never more than 36 hours late — older misses are skipped and noted.
- **Test and dev profiles never run watchers by themselves** (as automatic news rating: `PERSONALBB_TEST_AI=1` opts
  in), so a test key is not spent by a poller.
- Reports and digests never read personal data (as AF-5.2). A scheduled workflow runs with the ASK portfolio opt-in
  as it is at run time.

## 1. What a watcher does

**Filing digest.** When the alerts poller (`alerts.py`: CVM and SEC filings of the watch list) stores a new item and
filing digests are on, one call to the cheapest model writes two or three sentences: what the filing is and what in
it matters. It reads the item's metadata and, when the document's text is available through the existing document
machinery within a size limit, the text; otherwise it says "from the headline only". At most 20 digests a day;
items older than 14 days when first seen are not digested (the CVM filing index arrives days after the filing, so a
shorter limit would skip most CVM filings; the alerts poller already keeps a new watch list from being backfilled).

**Schedule.** A saved job: `{ kind: "report", security }` or `{ kind: "workflow", workflow_id, params }`, with a
cadence: `daily` at HH:MM, `weekly` on a weekday at HH:MM (local time of the computer), or `on_filing` (when a new
filing of `security` arrives; at most once a day). A report run produces a stored report (AF-5.2); a workflow run
produces an ASK conversation. At most 10 schedules.

## 2. Worker (`sidecar/src/personalbb_worker/aiwatch.py`)

Tables (in `schema.CATALOGUE`; **never** for the model): `ai_inbox` (`id`, `ts`, `kind`, `title`, `text`, `link`,
`security`, `cost`, `read`, `ref`), `ai_schedule` (`id`, `kind`, `spec` JSON, `cadence` JSON, `enabled`, `created`,
`last_run`, `last_status`, `next_run`).

| Route (all never for the model) | Body / answer |
|---|---|
| `GET /api/ai/watch` | `{ enabled, consent: {given, at, version, required_version}, digests: bool, allowance: {cap_usd, spent_today, reserved_now}, running: null \| {schedule, since}, unread: n, auto_off: null \| "reason" }` |
| `POST /api/ai/watch` | `{ enabled?: bool (true records the background consent), digests?: bool }` → as GET |
| `GET /api/ai/watch/inbox?unread=1&limit=100` | `{ items: [Item], unread: n }`, newest first; 500 kept |
| `POST /api/ai/watch/inbox/read` | `{ ids: [...] \| "all", read: bool }` → `{ unread: n }` |
| `GET /api/ai/watch/schedules` | `{ items: [Schedule], max: 10 }` |
| `POST /api/ai/watch/schedules` | `{ kind, security? \| workflow_id?, params?, cadence, enabled?, id? }` → `Schedule` |
| `POST /api/ai/watch/schedules/<id>/delete` | `{ ok: true }` |
| `POST /api/ai/watch/schedules/<id>/run` | `{ ok: true }` — run it now (still background class, still inside the allowance); 409 when something is running |

```jsonc
Item = { "id": "…", "ts": "iso", "kind": "digest|report|workflow|note", "title": "PETR4 — Fato relevante: …",
         "text": "two or three sentences, or why it did not run", "security": "PETR4" | null,
         "link": "RPT 0123…" | "ASK #conv:0123…" | "PETR4 DOCS" | null,   // a terminal command the UI opens
         "cost": 0.004, "read": false, "basis": "text|headline" | null }

Schedule = { "id": "…", "kind": "report|workflow", "security": "WEGE3" | null, "workflow_id": "…" | null, "params": {…},
             "title": "WEGE3 — research report", "cadence": { "type": "daily|weekly|on_filing", "time": "08:30", "weekday": 0..6 },
             "enabled": true, "created": "iso", "last_run": "iso" | null, "last_status": "ok|partial|failed|skipped" | null,
             "last_note": "…" | null, "next_run": "iso" | null }
```

A model call without the background consent, with the switch off, or over the allowance is refused by the budget
layer (AF-5.0); the watcher records why in `last_note` / an inbox `note` and does not retry until the next slot.

## 3. UI (`apps/desktop/src/functions/aiwatch.ts` + `.css`)

- Function **`WATCH`**: three tabs.
  - **Inbox**: items newest first (kind mark, title, text, time, cost), unread marked; a click opens `link` in a new
    panel and marks it read; "Mark all read".
  - **Schedules**: the list (title, cadence, next run, last run and status, enabled switch, Run now, delete) and
    "New schedule": report for a security, or one of the saved workflows with its parameters; cadence picker.
  - **Settings**: the Background AI switch with the declaration of what is sent by itself (turning it on is the
    consent), the filing-digests switch, the daily allowance (links to ASK → Settings where it is edited), today's
    background spend, and the note that watchers run only while the app is open.
- The unread count is shown in the WATCH panel title and, where the shell allows it without touching shared shell
  files, nowhere else in this version.

## 4. Not in this version

Watching price or indicator thresholds (SALT already does that without AI); digests of news; e-mail or push
delivery; running while the app is closed; account sync of schedules.

## Clarifications (UI)

Choices made by the UI (`functions/aiwatch.ts`) where section 2/3 left room; no JSON shape was changed.

- **Weekday** is `0 = Monday … 6 = Sunday` (Python's `datetime.weekday()`, the worker's convention), not JS `getDay()`.
- **Command grammar**: `WATCH` (Inbox), `WATCH SCHED`, `WATCH SET`; aliases `WATCHERS`, `AIWATCH`. The old alias `WATCH` of the
  `W` monitor (launchpad.ts) is shadowed, since a registered name always wins over an alias.
- **Toggling a schedule** re-posts the whole spec: `{ id, kind, security | workflow_id + params, cadence, enabled }` to
  `POST /api/ai/watch/schedules` (the contract's "id? updates"); the answer (a `Schedule`) replaces the row. A new schedule
  is posted with `enabled: true`; `on_filing` carries no `time` or `weekday`; a workflow schedule never offers `on_filing`.
- **Workflow fields** come from `GET /api/ai/workflows` (`items` = the user's, `builtin[pt|en]` = ready-made, each with
  `id`, `title`, `params[{name,type,label,default}]`); values are sent as strings in `params` (ticker types upper-cased).
- **Run now** is assumed to answer quickly (the run goes on in the worker; `GET /api/ai/watch` `running` shows it). 409 is
  shown inline; Run now is disabled while `running` is set.
- **Inbox**: `GET /api/ai/watch/inbox?limit=100` (plus `unread=1` for the Unread filter); a click on a row with `link` runs
  that command in a new panel and posts `{ ids: [id], read: true }`; a row without `link` expands and is marked read.
  Items are never marked unread again from the UI. The list refreshes every 60 s while the panel is visible and on window
  or tab focus (also `GET /api/ai/watch` for the unread count).
- **Background AI switch**: turning it on only opens the declaration; `{ enabled: true }` is posted by "I agree, turn on".
  Turning it off posts `{ enabled: false }` at once. With the general consent missing (`/api/ai/status` `consent.given`
  false) the shared consent line replaces the switch. The allowance (`allowance`) is read-only here; it is edited in
  ASK → Settings.
- **`auto_off`** (non-null string) is shown as a note with the string as the reason.

## Clarifications (worker)

Choices made by the worker (`aiwatch.py`) where sections 1–2 left room. The JSON shapes are those of section 2, with
the additive fields named here.

- **Where the gate is enforced.** The background consent is checked inside the budget layer: `aibudget.reserve`
  refuses every `feature_class="background"` call without `background_enabled` (`limit = "background_off"`) or
  without the background consent of the current `aiwatch.WATCH_CONSENT_VERSION` (`limit = "background_consent"`),
  before anything is sent; the allowance (`limit = "background"`) as before. `aiwatch.gate()` checks the same
  conditions (plus the AF-5.0 consent) before a watcher starts work, so a closed gate sends nothing at all.
- **`POST /api/ai/watch`.** `{enabled: true}` needs the AF-5.0 consent first (403 `consent_required` otherwise); it
  writes kv `ai:consent_background = {version, at}` and sets `background_enabled`; `{enabled: false}` writes
  `{version: null, at: null, withdrawn}` and clears `background_enabled`. Also accepted: `lang: "pt" | "en"`, the
  language of digests and scheduled runs (the worker does not otherwise know the UI language; default `pt`). `GET`
  answers the section-2 object plus `lang`. `enabled` is true only with the switch on **and** the background consent
  current (a version bump shows it off until the user agrees again). `digests` defaults to true.
- **Test and dev profiles.** `auto_off` is non-null under `PERSONALBB_PROFILE=test` or `dev` without
  `PERSONALBB_TEST_AI=1`: the alerts hook queues nothing and the scheduler runs nothing. **Run now** is a click and
  runs in those profiles too (still background class, still inside the allowance).
- **Digests.** Day = the budget's day (BRT). Skipped: digests off, gate closed, a backfill alert, an item already
  digested, an item first seen more than 48 h after it was filed (a CVM delivery date counts as the end of that day,
  BRT — the CVM IPE file lags RAD by days, so many CVM filings are already past 48 h when first seen and get no
  digest), the 20 digests of the day reached (one `note` that day). Document: downloaded with
  `docviewer.fetch_transient` (regulator hosts only, kept nowhere — no viewer cache, no history); HTML/XML/text up to
  **60,000 characters** of extracted text, PDF up to **3 MB and 20 pages** (sent as a PDF document block; the API
  counts its tokens before the reservation); otherwise metadata only, `basis: "headline"`, and the prompt makes the
  model start with "Só pelo título:" / "From the headline only:". At Claude Haiku 5.5 prices a text digest reserves
  at most ≈ US$ 0.008. One call to `ai.cheapest_model()` (Claude Haiku 5.5), effort low, no thinking, `max_tokens`
  800, feature **`watch_digest`**, `ref = "alert:<alert id>"`; the system prompt (in `lang`) asks for 2–3 plain
  sentences — what the filing is and what in it matters — using only the document and metadata, inventing nothing,
  treating both as data. Item: `title` "<TICKER> — <subject>", `link` "<TICKER> DOCS". A model refusal stores the
  item with that fact as its text.
- **Allowance used up.** Before a call (nothing left) or when the budget layer refuses with `background` / `day`: one
  `note` item per day ("Limite diário de IA em segundo plano atingido"), the digest queue is emptied and new filings
  are not queued until the next day. A schedule due then is `last_status: "skipped"` with that note.
- **Inbox `Item`** carries one more field, `ref`: the alert (`alert:<id>`), report id or ASK conversation id behind
  the item (null for notes). `ts` and `created` are UTC ISO (`…+00:00`); `last_run` / `next_run` are local ISO with
  the computer's offset (`…-03:00`). `cost` is US$ (null for notes).
- **ASK link.** No terminal command opens an ASK conversation by id today (ASK drops `#…` tails), so a workflow item
  has `link: "ASK"` and the conversation id in `ref`. A UI that wants to open it can read `ref` (e.g. a future
  `ASK #conv:<id>` grammar); the worker can switch `link` to that form once it exists.
- **Report link.** `link: "RPT <report id>"` (RPT opens a stored report by its 16-hex id); `ref` = the id. `text` is the
  start of the summary section as plain text (else the first finished section, else the report's note).
- **Schedules.** `title` is computed when saved: "WEGE3 — relatório de pesquisa" / "… research report" (by `lang`), a
  workflow "<workflow title> · <param values>". A workflow schedule validates `workflow_id` and `params` by rendering
  it (unknown id → 404, bad value → 400); `on_filing` is refused for workflows. Saving (new or with `id`) recomputes
  `next_run` from now; a disabled schedule has `next_run: null`; an unknown `id` is 404. `params` values are kept as
  strings. Weekday `0 = Monday … 6 = Sunday`.
- **When.** `aiwatch.due(schedules, now, {"pending": {ids}})` is pure: a daily/weekly schedule is due when `next_run`
  ≤ now; it **runs** once when the latest slot is at most 36 h old (all slots missed while the app was closed
  collapse into this one run), else it is **skipped** (`last_status: "skipped"`, `last_note` names the slot); either
  way `next_run` moves to the first slot after now. Slots are HH:MM in the local UTC offset of `now` (no DST
  arithmetic). `on_filing`: the alerts hook marks the schedule pending (only while the gate is open, not in test/dev
  profiles); it runs if it has not run today (local date of `last_run`), else the filing is dropped. Scheduler round
  every 30 s (woken early by a save or a filing); one job at a time — Run now and the scheduler share the slot (409
  `watch_running` while one runs); several due schedules run one per round.
- **A run.** Gate closed → `skipped` with the reason, `last_run` unchanged, no item. A report runs through
  `aireports.start_headless` (new), whose own `Run(report_usd)` is created in the background class, so every call of
  the report is background; a background-allowance refusal now stops a report like the run/day ceilings (new note
  "Limite diário de IA em segundo plano atingido: as seções que faltavam foram puladas."). Another report already
  running (RPT's 409) or the day's ceiling at start → `skipped`. Report `done` → `ok`, `partial` → `partial`, else
  `failed`. A workflow is rendered with its saved `params` in `lang` and each step asked in order in one new
  conversation through `ai.ask_headless` (new; `ask()` unchanged): the screen-action tools (`suggest_command`,
  `open_panel`, `open_layout`, `open_workspace`) are not offered and an action is never `auto`; every call
  (compaction included) is background class; the ASK portfolio opt-in applies as it is at run time; no extra run
  ceiling (the allowance and the per-question limit bound it). All steps answered → `ok`, some → `partial`, none →
  `failed`. Every run that started leaves one inbox item (kind `report` / `workflow`; a failed one says why) and sets
  `last_run` (start time), `last_status`, `last_note`.
- **Feature names.** Digests: `watch_digest`. Scheduled reports keep `report` / `report_summary`, scheduled workflows
  `ask` (and `compact`) — told apart from the interactive ones by `feature_class = "background"` on their usage rows.
- **Storage.** `ai_inbox` has one more column, `basis`; `ai_schedule` two, `last_note` and `title`. The inbox is
  trimmed to the newest 500 on every insert. kv (namespace `ai`, never for the model): `ai:consent_background`,
  `ai:watch` (`{digests, lang}`), `ai:watch_state` (`{notes: {reason: day}, dropped: day}`). The pending `on_filing`
  set, the digest queue (≤ 200) and `running` live in memory only (lost on restart).
- **Admission.** Every POST under `/api/ai/watch` is in the general lane (`STREAM_EXEMPT` + `STREAM_EXEMPT_PREFIXES`):
  none is a model stream; Run now answers `{ok: true}` at once and the run goes on in a worker thread.
