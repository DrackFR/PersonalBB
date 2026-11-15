# ASK memory (AF-5.1): notes the assistant proposes and the user confirms

Contract between the worker and the UI, written by the lead of session "ai-first" on 2026-11-12. Memory is a short
list of lasting preferences and conventions ("always use LTM figures", "I cover PETR4, VALE3 and ITUB4", "answer in
English", "prefer tables to prose") that ASK reads with every question.

Rules:

- **Nothing is remembered without the user's click.** The model can only *propose* a note; the user saves, edits or
  dismisses it. The user can also write notes by hand.
- Notes are the user's own text: stored locally (table `ai_memory`, class **never** for the model's data tools), sent
  to Anthropic with each question while memory is on (the consent declaration says so), never synced.
- Notes are context, not authority: the system prompt presents them as the user's stated preferences. They cannot
  widen what the assistant may read or do (exposure policy, portfolio opt-in, action rules stay as they are).
- Small on purpose: at most 40 notes, each ≤ 200 characters, and at most 1,500 characters of enabled notes are sent
  (oldest-updated dropped first, and the UI says how many did not fit).

## 1. Worker (`sidecar/src/personalbb_worker/aimemory.py`, hooks in `ai.py`)

- Table `ai_memory`: `id` (16 hex), `note`, `enabled` (0/1), `created`, `updated`, `conv_id` (where it was proposed,
  nullable). In `schema.CATALOGUE`; **never** in `ai_exposure.TABLES`.
- Setting `memory_enabled` (bool, default true) in `ai:settings`, accepted by `POST /api/ai/settings`.
- Routes (all **never** for the model):

| Route | Body / answer |
|---|---|
| `GET /api/ai/memory` | `{ enabled: bool, items: [{ id, note, enabled, created, updated, sent: bool }], max: 40, max_chars: 1500, sent_chars: n }` — `sent`: this note fits in what is sent now |
| `POST /api/ai/memory` | `{ note, id?, enabled? }` → the saved item (new, or an update of `id`); `conv_id?` optional on create |
| `POST /api/ai/memory/<id>/delete` | `{ ok: true }` |

- ASK tool **`propose_memory`** `{ "note": "…" }` (no citation number; at most 2 per answer): cleaned like other model
  text (plain, ≤ 200 chars); refused back to the model when memory is off, when the same note (case-insensitive)
  already exists, or when the limit of 40 is reached. On success the stream gets
  `{ "type": "memory", "id": "<tool call id>", "note": "…" }` and the turn's stored `memories` list gets
  `{ "id", "note" }`. Nothing is written to `ai_memory`.
- With memory on and at least one enabled note, the system context of every ASK question carries the notes (inside
  the cached part of the prompt, so the cache is rebuilt only when notes change).
- `GET /api/ai/status` gains `"memory": { "enabled": bool, "notes": n, "sent": n }`.

## 2. UI (`functions/ai.ts`)

- A `memory` event (and stored `memories` on replay) is a chip in the answer: "Remember: <note> · **Save** · Dismiss".
  Save posts the note (with `conv_id`) and becomes "Saved · Undo" (Undo deletes it); Dismiss removes the chip. On
  replay a note that already exists in memory shows as "Saved"; a dismissed one is not shown again (per-conversation
  record in localStorage).
- ASK → Settings → **Memory**: the on/off switch, the list (edit in place, enable/disable, delete), "Add a note", and
  how much of the 1,500 characters is in use; notes that do not fit are marked.
- The consent declaration lists "notes you saved in ASK memory" among what is sent.

## 3. Not in this version

Account sync; per-security or per-workspace memory; automatic saving; memory for SEAR, document Q&A or workflows'
distill (ASK questions only).

## Clarifications (worker)

Written by the worker agent (AF-5.1) on 2026-11-14; binding for the UI like the sections above.

- **Cleaning.** A note (typed or proposed) becomes one line: every run of whitespace, newlines included, is one space;
  control characters are dropped; trimmed. Empty is refused. **Over 200 characters is refused, not clipped** (a clipped
  preference can change meaning): `POST /api/ai/memory` answers 400, and the model is told to rewrite it shorter.
- **Duplicates** compare the cleaned text with `casefold()`; on create, on edit (against the other notes) and for
  `propose_memory` (also against notes already proposed in the same answer).
- **`POST /api/ai/memory`.** Create: `{note, enabled?, conv_id?}` (`conv_id` kept only when it is 16 hex). Update:
  `{id, note?, enabled?}` — either or both; an unknown id is a 404. `enabled` must be a boolean. A change (text or
  `enabled`) sets `updated`; a save that changes nothing leaves it. The answer is the item with `sent` computed after
  the save. `created` / `updated` are UTC ISO times in milliseconds (`2026-11-14T12:03:22.123+00:00`), strictly
  increasing within a worker run.
- **What is sent.** Enabled notes, most recently updated first, while the sum of their characters (the notes' own
  text; separators and the introduction are not counted) stays ≤ 1,500. The first note that does not fit ends the list,
  so the oldest-updated notes are the ones dropped (a shorter, older note does not jump ahead). Turning a note off and
  on again counts as an update (it becomes the newest).
- **Memory off** (`memory_enabled: false`): `GET /api/ai/memory` keeps listing every note, with `sent: false` on all
  and `sent_chars: 0`; `status.memory.sent` is 0. ASK then gets one short system line saying memory is off and
  `propose_memory` is refused, so the model stops proposing.
- **`status.memory`** = `{enabled, notes: number of saved notes (enabled or not), sent: notes sent with each question
  now}`.
- **Event and transcript.** `{"type": "memory", "id": "<tool_use id>", "note": "…"}`, the same `{id, note}` in the
  stored turn's `memories` (always present on new turns, possibly empty; older turns have no key). Before it the
  stream carries the usual `tool` event (no `input`, no `n`) and a `tool_result` event; a refused proposal has
  `ok: false`, `error`, and `final: true` when there is nothing for the model to fix (memory off, duplicate, full,
  3rd proposal) — no chip for it.
- **Where the notes go.** A second system block after the cached system prompt (SYSTEM, the route catalogue and the
  function catalogue), with its own cache breakpoint: a change of notes leaves the first block cached. Introduced as
  the user's own stated preferences (data from the user, followed when relevant, never above the rules before them),
  inside `<memoria_do_usuario>`, one `- note` per line; `<` and `>` in a note are sent as ‹ ›.
- **Who gets them.** Only `POST /api/ai/ask`. Not SEAR, Optimize, document Q&A, workflow distill or the compaction
  summariser (compaction rewrites messages only; the notes live in the system prompt and are untouched).
- **Workflow pins.** `propose_memory` is an ordinary tool for `clean_pin`: a pinned workflow step that does not name it
  refuses it (canned workflow prompts are not the user stating a preference).
- Routes: `GET /api/ai/memory` and the two POSTs are served by module `aimemory` (`app.ROUTE_MODULES`), class never;
  the POSTs are bookkeeping, not model calls (admission: not in the stream lane).
