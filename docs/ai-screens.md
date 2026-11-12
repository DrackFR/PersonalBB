# AI screens (AF-4): whole workspaces from one prompt, "ask about this panel", plain language on the command line

Contract between the worker and the UI, written by the lead of session "ai-first" on 2026-11-12. It builds on
`docs/ai-panels.md` (AF-3). Three pieces:

1. **`open_workspace`** — ASK assembles a whole workspace (a named tab of several panels, arranged and linked), made
   of existing terminal functions and, when the user wants something no function shows, the AI panel it built in the
   same answer.
2. **Ask about this panel** — every panel's menu can hand that panel to ASK as the subject of the next question.
3. **Plain language on the command line** — text that is not a command goes to ASK instead of an error.

Rules kept from the earlier phases: the model writes data, never markup or code; it can only name functions of the
catalogue (`ai.clean_command`); nothing personal reaches it without the portfolio opt-in; no model call is made to
draw or restore a screen.

## 1. `open_workspace`

### Tool input (an action tool, like `open_layout`)

```jsonc
{
  "name": "PETR4 — earnings desk",                 // text 1..40; the tab's name
  "why": "one line shown with the chip",           // text ≤ 160
  "layout": "auto",                                // "auto" | "cols" | "1p2" | "2x2" (default auto)
  "panels": [                                       // 1..8, in reading order
    { "command": "PETR4 CHART 1Y", "group": "A" }, // an existing function; group: "A".."F" or absent
    { "command": "PETR4 FIN A", "group": "A" },
    { "draft": true, "group": "A" }                // the AI panel built by build_panel in this conversation (the latest)
  ]
}
```

- `command` passes `ai.clean_command` with the conversation's function names (so no ASK, no RTN, no shell words).
  `AIP <id>` is allowed here (a saved panel the user attached).
- `{ "draft": true }` needs a `build_panel` draft in this conversation (this answer or an earlier one); the worker
  replaces it with the command **`AIP DRAFT <conv 16 hex> <draft 16 hex>`**. At most 1 draft entry per workspace.
- Panels sharing a `group` are linked: a security typed in one reaches the others.
- At most 1 workspace per answer; it counts as one action (`MAX_ACTIONS`).
- A rejected input goes back to the model with the reason, as for `open_panel`.

### Stream event and stored action

```jsonc
{ "type": "action", "kind": "open_workspace", "id": "<tool call id>", "name": "PETR4 — earnings desk",
  "why": "…", "layout": "auto", "auto": true,
  "panels": [ { "command": "PETR4 CHART 1Y", "group": "A" }, { "command": "AIP DRAFT 0123… 89ab…", "group": "A", "draft": true } ],
  "commands": ["PETR4 CHART 1Y", "PETR4 FIN A", "AIP DRAFT 0123… 89ab…"] }   // same order; kept so older UI code that lists `commands` still works
```

The same object (without `type`) is kept in the turn's `actions`.

### What the UI does with it

- It **creates** the workspace (a user workspace + its tab) and shows a chip in the answer:
  "Created workspace PETR4 — earnings desk · 6 panels · **Open** · Undo". It does **not** switch to it by itself:
  switching disposes the ASK panel, which would cut the answer being written (and a cut answer is booked at its
  worst-case cost). **Open** is enabled once the answer has finished; Undo removes the workspace and its tab (after a
  confirm if the user has changed it since).
- With `auto` false (Settings → Run actions automatically off) or in a replayed conversation, nothing is created: the
  chip offers "Create workspace".
- A name already taken gets a suffix (" 2", " 3").
- Layout: `auto` = the preset the terminal picks for that many panels; `cols` = side by side; `1p2` = one large and
  two stacked (3 panels); `2x2` (4 panels). A preset that does not fit the panel count falls back to `auto`.

### Draft panels as screens

`AIP DRAFT <conv> <draft>` draws a draft straight from its conversation, so a workspace can hold a panel the user has
not saved yet:

| Route (never for the model) | Answer |
|---|---|
| `GET /api/aipanel/draft/<conv>/<draft>/data?sec=…` | the `resolve` result of that draft's spec (`panel.saved` false, `panel.id` null, plus `panel.draft` and `panel.conv`) ; HTTP 404 `{error}` when the conversation or the draft is gone |

The AIP toolbar shows a "draft" badge and **Save**; after saving, the panel re-runs itself as `AIP <id>` so the
workspace then holds the saved panel. If the conversation was deleted the panel says so and offers the Library.

## 2. Ask about this panel

- UI: an entry "Ask AI about this panel" in every panel's ⋮ menu (not on ASK, SEAR or system panels). It opens or
  focuses ASK with an attachment chip "Panel 3: PETR4 CHART 1Y"; nothing is sent until the user sends.
- `ctx.attach` item: `{ "kind": "screen", "slot": 3 }`. The slot is the panel's number in `ctx.panels` of the same
  question (the screen-awareness list). The worker keeps it only if that slot is in the sanitised panel list, and adds
  to the context line that the question is about that panel, to be read with `read_panel`. A personal panel without
  the opt-in stays hidden as it is today: the model is told the panel is not available and why.
- At most 3 screen attachments per question.

## 3. Plain language on the command line

Text typed in the command line that is not a command (unknown function, several words) no longer ends in
"Função desconhecida": the search dropdown's first row becomes "Ask ASK: <text>" and Enter sends it to ASK, as the
"Perguntar ao ASK" tab already does. A single unknown word still reports the unknown function. Questions ending in
"?" keep going to SEAR as today.

## 4. Not in this version

Positions and sizes chosen by the model beyond the presets; editing an existing workspace by conversation; workspaces
spanning several monitors; saving a draft automatically.

## 5. Clarifications (worker, AF-4, 2026-11-12)

Choices where sections 1–2 were silent; the JSON shapes above are unchanged.

- **Text**: `name` and `why` are cleaned like other model text (`ai._text`: control characters dropped, clipped with
  "…" to 40 / 160 characters); an empty `name` is an error. `layout` absent or "" = `auto`. `group` is accepted in
  either case and sent upper-case; absent / "" = no `group` key in the panel entry.
- **Panel entries in the event**: a command entry is `{command, group?}`; the draft entry is
  `{command: "AIP DRAFT <conv> <draft>", draft: true, group?}` (no `draft` key on the others). `commands` lists every
  entry's command in order (duplicates kept: the same function may appear twice, e.g. in two groups).
- **Commands**: `clean_command` upper-cases, so `AIP 0123…abcd` arrives as `AIP 0123…ABCD` (the UI lower-cases the
  id, as AF-3 says). A model-written `AIP DRAFT …` command is refused ("use {draft: true}") so the model cannot point
  at a draft of another conversation.
- **Rejections** name every problem at once (`; `-separated, "painel N: …"), as `rejeitado: … Corrija a entrada e chame
  de novo.`; the `tool_result` event has `ok: false, error`.
- **Order in the loop**: open_workspace is validated when the call arrives (it takes its action slot then, so it
  counts toward `MAX_ACTIONS` with the open_panel/open_layout calls of the same response), but its `action` event and
  tool result come **after the response's outputs** (charts, tables, build_panel). So a `build_panel` in the same
  response counts whatever the order of the two calls, and the `panel` event always precedes the `action`. A
  workspace's `action` is emitted after the open_panel/open_layout actions of the same response.
- **Draft**: "latest" = the newest `kind: "panel"` output of the current answer, else of the newest earlier answer.
  No draft → rejected ("não há painel montado com build_panel nesta conversa…"), and the action slot is freed for a
  corrected call. If a `build_panel` of the **same response** was rejected, a workspace holding `{draft: true}` is
  rejected too (it would otherwise show an older draft).
- **Early stop**: a response with text whose calls are only output tools and/or `open_workspace`, all accepted, ends
  the answer without another model call (as for charts and panels). open_panel/open_layout keep their old behaviour.
- **auto off**: the event and the stored action have `auto: false`; the model is told the workspace was shown as a
  button to create.
- **Draft route**: looks the draft up in the conversation's stored transcript (`ai_conv.transcript[*].outputs`, the
  newest match). 404 `{error}` texts: "conversa não encontrada (apagada?)…" or "rascunho não encontrado…" (also for a
  malformed id). `?sec=` overrides the spec's security as in `/api/aipanel/<id>/data`; without it the spec's own.
- **Screen attachments**: kept as `{kind: "screen", slot}` in the stored user turn's `ctx.attach` (raw, as sent); at
  most 3 distinct slots, integers only (`"1"` / `true` are dropped), only slots in that question's sanitised panel list;
  they do not count toward the 5 other attachments. Context line: "anexado pelo usuário: painel N da tela (PETR4 CHART
  1Y) — a pergunta é sobre este painel; leia-o com read_panel(slot=N)"; hidden personal: "… painel pessoal oculto, não
  disponível para a IA (… ASK → Ajustes → Permitir acesso à carteira)…"; system: "… painel do sistema oculto, uma
  tela do sistema não disponível para a IA". Optimize (`/api/ai/optimize`) gets no panel list, so it drops them.

## Clarifications (UI) (aiscreen-ui, 2026-11-12)

Choices the UI made where sections 1–3 were silent; the JSON shapes above are unchanged.

- **Host event.** ASK parses each workspace command itself (`command.ts parse`); an unparseable one, or one whose
  function is RTN (and aliases) or ASK, is left out and listed on the chip ("left out: …"). It hands the contexts to
  the shell through the window event `pbb:ask-workspace` (`functions/ai.ts ASK_WORKSPACE_EVENT`, handled in
  `main.ts`), which stores a user workspace (`pbb.views`) and adds its tab after the current one without switching.
  The result is `{ name, created, skipped, open(), undo(), exists() }`. A popped-out window has no host: the chip
  offers "Create workspace" and a click says to use the main window.
- **Name.** The model's name, trimmed to 40 characters ("ASK" if empty); taken by a built-in or user workspace → " 2",
  " 3"… The final name is remembered per tool call id in localStorage `pbb.ask.ws.made`, so a replayed answer finds the
  workspace it created even with a suffix.
- **Layout.** `auto` = what recipes use: 3 panels → 1+2, 4 → 2×2, otherwise the near-square grid. `cols` fits 2–4
  panels (3 → the "3 side by side" preset, 2 and 4 → an equal row of columns); more than 4 side by side would be
  unreadable, so it falls back to auto. `1p2` fits 3, `2x2` fits 4. Group letters other than A–F are ignored (no group).
- **Chip states.** live + `auto`: "Created workspace <name> · N panels · Open · Undo" (+ why, "with the panel draft"
  when a draft entry is in it, left-out commands). **Open** is disabled while *any* answer of this ASK is being written
  (switching would cut it), with a tooltip saying so. **Undo** deletes the workspace and its tab; it asks first when the
  stored workspace's panels (group, function, security, tails — positions and sizes do not count) differ from what was
  created (e.g. the draft was saved, a panel was changed); if the workspace is the open one, the neighbour tab opens.
  After Undo: "Workspace removed … · Create again". `auto` false, or a replay whose workspace is gone: "Workspace <name>
  · N panels · Create workspace" (+ **Open** when a workspace with the model's name exists). A replay whose remembered
  workspace still exists: "Workspace <name> · N panels · Open · Undo".
- **AIP DRAFT.** `AIP DRAFT <conv> <draft> [SEC]` (the parser upper-cases; the UI lower-cases both ids and checks 16
  hex). Toolbar: title, a "draft" pill and **Save** (`POST /api/aipanel {spec, conv_id}`), security field, Refresh,
  Edit with ASK (attaches the spec with `id: null`), Library. After Save the panel re-runs in place as `AIP <id> [SEC]`
  (`v.retail`, so the workspace stores the saved panel) and the save goes into `pbb.ask.panels.saved` (the ASK draft
  card then shows "Saved"). A draft already saved from ASK shows "Saved · vN — open" instead of Save. HTTP 404 →
  an empty state ("the ASK conversation that built it was deleted") with buttons to the Library and to ASK; a malformed
  reference shows the same state with the expected form.
- **Ask about this panel.** The ⋮ menu entry (main window only; not on ASK, SEAR, RTN/aliases, empty or popped-out
  panels) marks the panel's root with `data-ask-ref` and dispatches `pbb:ask-about-panel {ref, label}`; `ai.ts` turns
  it into the attachment `{kind: "screen", ref, label}` through the existing hand-off (`pbb:ask-attach`, else
  `pbb.ask.pending.attach` + a new ASK panel). The chip reads "Panel <current number>: <command>" (the number is
  re-read from the panel when the box gets focus; a closed panel's chip is struck through). At send time the ref
  becomes `{kind: "screen", slot}` with the slot in that question's `ctx.panels`; a panel that is gone or not listed
  (closed, popped out, beyond the 12 listed) is dropped with a toast. A hidden personal panel is still sent (its slot
  is listed as `{slot, hidden}`), so the worker can say why it is not available. Up to 3; they do not count toward the
  5 other attachments. Regenerate re-sends a stored screen slot only if that slot is still listed. Optimize sends no
  screen attachments (no panel list).
- **Command line.** The "Ask ASK: <text>" row appears when the parser returns an error and the text has 2+ words,
  except a security followed by one word ("PETR4 XYZ", "AAPL US FOO": the mistyped-function error stays). It is the
  first row and preselected, unless a security search hit's name contains the whole text ("banco do brasil"): then
  that security is preselected (a security row under plain text opens the security alone). Enter / click sends the
  text as typed (case kept) through the existing "Ask ASK" path; Tab does nothing on that row.
