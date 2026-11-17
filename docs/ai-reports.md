# Research reports (AF-5.2): specialist passes, a debate and a synthesis

Contract between the worker and the UI, written by the lead of session "ai-first" on 2026-11-14. A report is a
company study ASK-style assistants write in parts: several specialists each read one side of the company from the
terminal's own data, a bull and a bear argue from what the specialists found, and a final pass writes the summary.
The user watches the sections arrive, and the finished report is kept in a library and reopened without any model
call.

Rules kept from the earlier phases:

- The model writes text and structured chart/table data, never markup. Everything is drawn with the terminal's own
  components and every figure carries its source tag.
- Every data call goes through `ai.api_get` / `ai.run_sql` (exposure policy, portfolio opt-in, side-effect refusal).
- Every model call goes through `ai.call` / `ai.stream` inside one **run** (`ai.Run`, AF-5.0) whose ceiling is the
  setting `report_usd` (default US$ 3): the report stops cleanly when the next call would not fit, and delivers what
  it has. Consent is required as for any model call.
- The user sees a quote before anything is spent, and starts the run with a click.
- In-app only in this version (user decision 2026-11-12: PDF export is for the future).

## 1. Shape of a report

```jsonc
{
  "id": "16 hex", "v": 1,
  "title": "WEGE3 — research report", "security": "WEGE3", "lang": "en|pt",
  "status": "running|done|partial|failed",        // partial: stopped, cut by the ceiling, or a section failed
  "created": "iso", "updated": "iso",
  "cost": 1.42, "ceiling": 3.0, "models": { "specialist": "claude-sonnet-5-5", "synthesis": "claude-opus-5-5" },
  "note": "…",                                    // why it is partial / failed, one line, or absent
  "sections": [ Section, … ],                     // in reading order (the summary first once written)
  "tools": [ Tool, … ]                            // every data call of the report: {n, name, input, ok, source, asof, error?, section}
}
```

`Section`:

```jsonc
{ "id": "summary|fundamentals|valuation|news|market|risks|bull|bear",
  "title": "…", "agent": "Fundamentals analyst",  // shown while it works
  "status": "queued|working|done|failed|skipped", // skipped: the ceiling was reached before it started
  "markdown": "…",                                // with [Tn] citation tags, numbers unique across the report
  "outputs": [ … ],                               // ai.clean_chart / ai.clean_table results (kind chart|table), ≤ 3 per section
  "cost": 0.21, "ms": 41000, "error": "…" }
```

Sections of version 1 (company report):

| id | Agent | Reads |
|---|---|---|
| `fundamentals` | Fundamentals analyst | profile, financial statements, scores, dividends |
| `valuation` | Valuation analyst | multiples and comparables, DCF / football field where available, estimates |
| `news` | News analyst | company news and news signals, filings and events calendar |
| `market` | Market analyst | price action, returns and drawdowns, volatility (GARCH / cones), options aggregates |
| `risks` | Risk analyst | what the four above found + risk statistics; lists the risks with their evidence |
| `bull`, `bear` | Bull / Bear | no data calls: argue from the sections above, citing their tags |
| `summary` | Lead analyst | no data calls: the conclusion, what would change it, what is missing; never a recommendation to buy or sell |

The first four run in parallel (at most 3 at a time), then `risks`, then `bull` and `bear` together, then `summary`.
A section that finds no data says so; missing data is never turned into zero.

## 2. Worker (`sidecar/src/personalbb_worker/aireports.py`)

| Route (all **never** for the model) | Body / answer |
|---|---|
| `POST /api/ai/report/quote` | `{ security, lang? }` → `{ security, title, sections: [{id, title, agent}], calls: n, worst_usd, typical_usd, ceiling_usd, models }` — no model call |
| `POST /api/ai/report` | `{ security, lang? }` → NDJSON stream (below); the report is stored from its first event |
| `GET /api/ai/report` | `{ items: [{ id, title, security, status, created, updated, cost, sections: n }], max: 100 }`, newest first |
| `GET /api/ai/report/<id>` | the report |
| `POST /api/ai/report/<id>/delete` | `{ ok: true }` |

Stream events (one JSON object per line):

```jsonc
{ "type": "report", "id": "…", "title": "…", "security": "…", "ceiling": 3.0, "models": {…},
  "sections": [{ "id", "title", "agent", "status": "queued" }, …] }
{ "type": "section_start", "id": "fundamentals" }
{ "type": "tool", "section": "fundamentals", "n": 4, "name": "api_get", "input": {…} }          // as ASK's tool events
{ "type": "tool_result", "section": "fundamentals", "n": 4, "ok": true, "source": "…", "asof": "…" }
{ "type": "section", "section": Section }                                                        // a finished (or failed / skipped) section
{ "type": "cost", "spent": 0.84, "ceiling": 3.0 }
{ "type": "note", "text": "…" }                                                                  // e.g. the ceiling was reached
{ "type": "error", "error": "…", "code": "consent_required|…" }                                  // fatal; a 403 before the stream for consent
{ "type": "done", "id": "…", "status": "done|partial|failed", "cost": 1.42 }
```

Closing the connection stops the run: calls in flight are booked at what was streamed (AF-5.0), the report is saved
as `partial` with the sections finished so far. At most 100 reports are kept (the oldest is dropped), and one report
runs at a time per worker (a second start answers HTTP 409).

Storage: table `ai_report` (`id`, `title`, `security`, `status`, `created`, `updated`, `cost`, `body` JSON), in
`schema.CATALOGUE`, **never** in `ai_exposure.TABLES`.

## 3. UI (`apps/desktop/src/functions/aireport.ts` + `.css`)

- Function **`RPT`** (alias `REPORT`): `RPT` alone is the library (reports with status, date, cost; open, delete) and
  a "New report" row (security field → quote → Start); `RPT <TICKER>` goes straight to the quote for that security;
  `RPT <id>` opens a stored report.
- Quote card: the sections that will be written, the models, "up to US$ X (ceiling), typically US$ Y", Start / Cancel.
- While running: the list of agents with their status (queued / working / done / failed / skipped) and the current
  data call, the spend against the ceiling, a Stop button; each section appears in the document as it finishes.
- A report: section navigation at the left, the document at the right (markdown through `md()`, charts and tables
  through the `aichart.ts` cards, numbered citation chips whose tooltip names the call), a header with status, date,
  cost and models, and a Sources list at the end.
- ASK can point to it like any function (`suggest_command` / `open_panel` with `RPT WEGE3`); it does not start a
  report by itself — the quote always asks first.

## 4. Not in this version

PDF or file export; reports on topics other than one listed company; editing a report by conversation; scheduled
refresh (AF-5.4); sync across computers.

## Clarifications (worker)

Choices made while building §2 (`aireports.py`, tests in `sidecar/tests/test_aireports.py`); the shapes above are
unchanged, these only fill gaps.

- **Section order.** `sections` (in the `report` event and the stored report) is always in reading order with the
  summary first — `summary, fundamentals, valuation, news, market, risks, bull, bear` — the summary `queued` until it
  is written last.
- **Section fields.** As in §1, plus: `model` on bull / bear / summary (the model that wrote it: after a ceiling stop
  the summary may come from the specialist model), `truncated: true` when the output cap cut the text, `ms: 0` for a
  section that never started; `error` only when not `done`. `outputs` holds the `ai.clean_chart` / `ai.clean_table`
  results as they are (`kind` chart | table, no `id`), at most 3.
- **`skipped`** also covers the sections not started because the run stopped (client gone, consent withdrawn); its
  `error` says why. A section that had started and was cut is `failed` with what it had written so far (often empty).
- **Report status.** `done` = all eight sections done; `partial` = something is not done and either something is done
  or the run was stopped by the client (a stop is always partial, as §2 says); `failed` = nothing done without a stop
  (every section failed, or consent was withdrawn before anything finished). `note` is one line: the ceiling, the day's
  budget, the stop, the consent error, or "n section(s) failed or were skipped".
- **Events.** `report` also carries `lang`. `tool` is sent for data calls only (`api_get`, `run_sql`, each with its
  `n`); `tool_result` carries ASK's fields (`id` = the tool_use id, `name`, `n`, `ok`, `source`, `asof`, `ms`, `error?`,
  `rows?` and the contract flags) plus `section`. Charts and tables arrive only inside their `section` event. A `cost`
  event follows every model call: `spent` is what the run recorded so far (settled calls and interrupted ones at what
  was streamed), not what is reserved. At most one `note` for the ceiling.
- **Tools rows** (`tools` of the stored report): `{n, name, input, ok, source, asof, error?, section}`, sorted by `n`;
  numbers are unique across the report (one counter shared by the parallel sections).
- **Library.** `GET /api/ai/report` → `items[].sections` = how many sections are `done`. A report stored as
  `running` by a worker that stopped (or a run whose stream was dropped and not yet collected) reads as `partial` with
  `note` "the worker stopped before the report finished" and its unfinished sections `skipped`. The 100 kept are the
  newest by `created`.
- **Quote.** Also returns `lang`, `worst_uncapped_usd` (the plan's worst case before the cap), `labels` (model display
  names) and `consent` (whether the user already accepted; the quote itself sends nothing and needs no consent).
  `calls` = 33 (five data sections × 6 calls + bull + bear + summary). With the default prices and settings, for one
  B3 company: worst US$ 3.00 (US$ 11.19 uncapped), typical about US$ 1.5.
- **HTTP.** Start: 403 `{error, code: "consent_required"}` without consent; 409 `{error, code: "report_running", id}`
  while another report runs (also for deleting the running report — stop it first); 400 for an invalid security,
  no API key or a day with nothing left. `GET`/delete of an unknown id: 404 `{error}`. **Stop** = abort the request
  (close the connection); there is no stop route.
- **Models and limits.** Specialists, bull and bear: the cheapest model of the price table that is not the Fast mode's
  (Claude Sonnet 5.5 today) at effort medium; the summary: the user's ASK model at the "normal" ASK effort. A data
  section: at most 6 model calls (the 6th with `tool_choice: none`, so it writes), output cap 8,000 tokens, each data
  result cut at 16,000 characters (ASK: 40,000), 3 data calls at a time; bull / bear 6,000, summary 8,000. At most 3
  sections at once. Report calls go **without the server-side refusal fallback**: its extra attempt is reserved at the
  dearest fallback price and would more than double every reservation under a US$ 3 ceiling; a refusal fails that one
  section instead.
- **Ceiling.** A call refused by the run's ceiling (or the day's) stops the report: sections not started are `skipped`
  and one `note` says why; sections already running finish or are refused at their next call. The summary is still
  attempted from what exists — with the synthesis model, else the specialist model (a refused attempt sends and costs
  nothing) — and is `skipped` when neither fits or nothing is done. The reservations make exceeding the ceiling
  impossible. Note: parallel sections reserve their worst case at once, so a stop can come before the real spend is
  near the ceiling.
- **Personal data.** Reports never read it (`allow_portfolio` is off for their calls and the catalogue has no personal
  routes), whatever the ASK setting.
- **Lanes (C13).** `POST /api/ai/report` is in the stream lane like `/api/ai/ask`; `/api/ai/report/quote` is exempt
  (general lane), as are the GETs and the delete.

## Clarifications (UI, af5-reports-ui, 2026-11-14)

Choices made in `functions/aireport.ts` where §1–3 leave room; no JSON shape changed.

- **Id or ticker.** `RPT <x>`: exactly 16 hex characters (any case) is a stored report id (`RPT <id>` → `GET
  /api/ai/report/<id>`, lower-cased); anything else is a security, read with the command line's market rules
  (`RPT AAPL US` → `AAPL.US`, `WEGE3 RPT` works too). No ticker is 16 hex characters. The library's "New report"
  field follows the same rule.
- **Quote.** The headline is "up to US$ min(`worst_usd`, `ceiling_usd`)", marked "(the ceiling)" when it equals the
  ceiling, then "typically US$ `typical_usd`" and "≈ `calls` data calls". `lang` sent with the quote and the run is
  the UI language (`pt`/`en`). A 403 `consent_required` on the quote or on the start shows ai.ts's consent line;
  `GET /api/ai/status` with `consent.given: false` disables Start and shows the same line. A 409 on start (the HTTP
  status before the stream) is shown inside the quote card, which stays.
- **Stream.** The UI reads `report` (plan, ceiling, models), `section_start`, `tool` / `tool_result` (matched by `n`,
  and by `section` when both carry it), `section` (a whole Section; replaces the plan entry by `id`), `cost`, `note`,
  `error` (fatal; consent code → consent line) and `done`. **Unknown event types are ignored**; an unknown section
  status is drawn as `queued`; a `section` whose id is not in the plan is appended. The agent list shows elapsed time
  while working and the section's `ms` when done (cost in the tooltip); the live line is "querying <route> <id>…"
  from the last `tool` event of that section (ai.ts `toolInfo`). Sections appear in plan order with `summary` first.
- **End of a run.** On `done` the panel re-runs itself as `RPT <id>` (the stored view; workspaces keep that). Stop
  (and closing the panel, or running another command in it) aborts the stream; when an id is known the panel opens
  `RPT <id>` about 0.8 s later. A report whose stored status is still `running` (another panel, or a save not done
  yet) shows a note with Refresh; the UI does not attach to a run it did not start. A stream that ends without
  `done` and without an `error` is reported as a dropped connection, with "Open what was kept" when an id is known.
- **Stored view.** Header: title, status badge (`running` blue, `done` green, `partial` amber, `failed` red), `note`
  when the status is not `done`, created, "US$ cost of US$ ceiling (ceiling)", models (`specialist` / `synthesis`
  labelled, other keys as written). A section `failed` shows its `error`; `skipped` shows `error` when present, else
  "the ceiling was reached before it started"; `queued`/`working` in a finished report shows "not written: the report
  stopped before this section finished". At most 3 `outputs` per section are drawn (`kind` chart|table, aichart.ts
  `outputCard`). Citation chips resolve against `tools` (tooltip from ai.ts: source · id · as-of, then the call); a
  click scrolls the Sources table to that row. Sources are grouped by the tool's `section` in plan order (calls
  without a known section go under "Other"). CSV export (panel menu) = the first table output in reading order.

## Run options on the quote screen (RQ-1 / RQ-2, 2026-11-17)

`POST /api/ai/report/quote` and `POST /api/ai/report` take an optional `options` object; every field defaults to the
settings, so a body without it (aiwatch schedules, older clients) runs exactly as before.

| Field | Values | Default |
|---|---|---|
| `ceiling_usd` | `aibudget.LIMIT_RANGES["report_usd"]` (0.10–100) | the `report_usd` setting |
| `specialist`, `specialist_effort` | a model of `ai.PRICES`, an `ai.EFFORTS` value | `specialist_model()`, `EFFORT` |
| `synthesis`, `summary_effort` | the same | the ASK "normal" mode model and effort |
| `sections` | subset of `fundamentals valuation news market risks debate` (`debate` = bull + bear), at least one data section; the summary always runs | all |
| `web` | `true` / `false` | `false` |

Sections left out are not run and not read by later ones. `web: true` gives every data section (the four plus risks)
the server-side `web_search` tool, `WEB_USES` (3) searches per call, a rule to cite web facts with a link, and puts
the searches in the quote (`web_searches`); each search is listed with the section's calls (`name: "web_search"`,
source `web`) and a `pause_turn` continues the section. The quote answers with `options` (the choices as applied),
`choices` (models with prices, efforts, ceiling range, defaults, optional sections, `web_uses`, `web_search_usd`) and
`all_sections` (the full plan, for the screen's switches); the stored report keeps `options`. A bad value is HTTP 400.
The screen remembers the last choices in `localStorage` (`pbb.rpt.options`), warns when web research is on, and
offers to raise the ceiling when the typical cost reaches 60 % of it.
