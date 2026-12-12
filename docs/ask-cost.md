# ASK cost policy: the daily AI ceiling as a reservation (C14, audit A09)

Code: `sidecar/src/personalbb_worker/aibudget.py` (reservations, estimator, limits) and the two functions of
`ai.py` that send a Messages request, `call()` and `stream()`. Tests: `sidecar/tests/test_ai_budget.py`,
`sidecar/tests/test_ask_policy.py`. What the user sees: ASK → Ajustes → "Política de custo".

## What was wrong (A09)

`_check_budget` compared the spend already recorded with the ceiling, and the cost of a call was recorded after its
answer. Several calls started together could all pass the check before any of them recorded anything, and a call
that failed, was cancelled or lost its stream recorded nothing at all. The ceiling stopped the *next* call; it did
not bound what running calls could cost.

## The rule now

Before any request leaves, the call reserves its **worst-case cost**. One SQLite transaction (`BEGIN IMMEDIATE`)
reads `spent today + open reservations of today`, checks `… + this reservation <= daily ceiling` and inserts the
reservation. The write lock is taken before the read, so the check and the insert are one atomic step for every
thread and every process that shares `personalbb.sqlite` (30 s busy timeout, as for every state connection). A call
whose worst case does not fit is refused before anything is sent, with a Portuguese / English message that says how
much is left and how much the call needs.

So at any moment, for each day: **recorded spend + open reservations <= ceiling**, where each open reservation is an
upper bound of what its call can still cost — with the two stated exceptions under "Where the bound is an
allowance". A database that cannot be written (read-only because its schema is newer than the worker) refuses the
call: no reservation, no spend.

Every model call goes through this: `ai.call` / `ai.stream` are the only functions that post to `/v1/messages`
(`test_only_call_and_stream_post_to_the_messages_endpoint`), and every other module spends through them — features
`ask`, `optimize`, `sear`, `workflow`, `doc_summary`, `doc_qa`, `news`, `news_rank`, `news_translate`, `sql`,
`ern_calendar`, `hypo_parse`, `krns_listener`, `compact`, `report`, `report_summary` (AF-5.2 research reports,
inside one run each), `watch_digest` (AF-5.4 filing digests), `watch_workspace` (PBB-15 optional workspace diff summary), and the KRNS AI family's on-click calls `krns_redline`,
`krns_brief`, `forensic` (THEMIS), `debate` (ATHENA, one run per debate), `qrank_note` (PLUTO) `argos` (ARGOS thesis check), `ern_note` (CLIO), `bt_critique` (RBT critique), `screen_parse` (DELPHI), `sector_primer` (GAIA),
`bi_brief` (BI's AI brief of an industry, on click, cached 30 min), `splc_extract` (SPLC's reading of a company's annual
report and of other filers' passages naming it, cheapest model, started by the screen on the first open of a company and
cached per set of filings), `brief_edition` (BRIEF's AI rewrite of a morning-brief edition: on a click, or the scheduled
build when Customize → Text = AI; never on opening, never in a test/dev profile unless PERSONALBB_TEST_AI=1), `aiod_note`
(AIOD's AI paragraph over the summary's numbered sentences, on click only, cached per facts and language),
`regs_brief` (REGS briefing note of one regulatory item, on click, cached per item, language and basis text),
`news_themes` (NI: one opt-in batch on a click, at most 40 stories, headline and lead only, to the cheapest model with
a closed schema, 400 a day, every story sent once and cached), `news_theme_brief` (NI/MCN: a 3–5 bullet channel digest
citing item ids, on click only, cached per channel, language and story set), `sector_view` (BI <industry> VIEW: one call to the cheapest model, effort low, 6,000 output tokens, only on a click after
the cost ceiling is shown, `estimate: 1` sends nothing; cached per node and language until Atualizar), `kpi_figures` (KPI: the opt-in reading of the charts, maps and infographics of one PDF, on a click, the whole PDF
sent to the cheapest model, about 2,600 tokens a page at most, cost ceiling shown before the click), `kpi_extract` (KPI / GUID / COV / CL / IFS: one reading of one company document by the cheapest model, started by the
screen on the first open of a company with nothing read and afterwards on a click, IFS reads up to 12 peers on one click;
stored per document and never repeated unless asked), `lab_designer` (LAB 25's panel draft from a typed request and an optional picture: one call on a click after the
consent box, cheapest model, the answer may only pick fields of the local catalogue) and
`doc_translate` (DOCV's translation of a document's paragraphs, on click;
`test_callers_of_the_model_are_the_known_features` fails
when a new one appears). `count_tokens` and the SOURCES key test spend no tokens and reserve nothing. The MCP bridge makes no
model call (the model is the MCP client's own).

## Worst case of one call

```
  input tokens × input price × cache-write multiplier        1.25 with cache_control (5 min), 2 with ttl "1h", else 1
+ max_tokens   × output price                                 thinking is inside max_tokens
+ web searches × (US$ 0.01 + 8,000 result tokens at the input price)      the tool's max_uses (ASK: 5)
+ one more attempt of all of the above at the dearest fallback target     only when the request has `fallbacks`
```

Prices are `ai.PRICES` (Anthropic's published table, checked on `ai.PRICES_CHECKED` = 2026-11-11), including the
Haiku long-prompt rate above 100k prompt tokens, plus `ai.FALLBACK_PRICES`: the published prices of the models a
refusal fallback may serve (Claude Opus 5 and Opus 4.8 at US$ 5 / 25, Claude Sonnet 5 at US$ 2 / 10). Nothing is
priced from outside those two tables:

* **A model without a price entry** (a request for one, or a served model neither table knows) is charged at the **dearest entry of the table** — today Claude Fable 5.1,
  US$ 10 / 50 per million. Before C14 it was charged at the Opus 5.5 price. The reservation row's note says so.
* **Server-side refusal fallback** (`fallbacks: "default"`, on for Opus 5.5, Sonnet 5.5 and Fable 5.1). When the
  model declines mid-answer the API bills that attempt and then a second attempt on another model. The documented
  targets are Claude Opus 5 and Opus 4.8 (Claude Sonnet 5 for Sonnet 5.5); which one a refusal category routes to is
  not published. The reservation therefore holds one more full attempt at the dearest of those targets
  (`aibudget.dearest_fallback()`, today Claude Opus 5; user decision of 2026-11-11: strict ceiling, real prices —
  before it the attempt was reserved at the dearest model of the whole table, Fable 5.1). At settlement
  `usage.iterations` (one entry per attempt) is charged, each attempt at its own model's price; the top-level usage,
  which covers only the last attempt, is used when it is larger.

### Input tokens: the estimator and its bias

In this order:

1. **Counted by the API** — a request that carries a `document` or `image` block (document summary, document
   question, the earnings calendar) is counted with `/v1/messages/count_tokens` (an unbilled request) before
   reserving. No bias. If a PDF cannot be counted the call is refused: there is no byte bound for a PDF.
2. **Exact prefix + bytes of the rest** — the API reports the exact prompt size of every answered request
   (`input + cache_creation + cache_read`). The worker keeps, in memory, the size of the last 512 answered requests
   keyed by a digest of `(model, system, tools, messages)`. A request that extends one of them — the next step of an
   ASK turn, the next question of a conversation — is that size plus the bytes of the appended messages (rule 3) and
   16 tokens per message. No bias on the prefix.
3. **Bytes** — the UTF-8 length of `system + tools + messages` as compact JSON, plus 1,000 tokens for the tool-use
   preamble and message framing. A token is at least one byte, so for text this is an upper bound. **Bias: it
   over-estimates.** By how much was not measured (no real API call was made while building this); the usual
   figures are 3–4 bytes per token for Portuguese/English prose and fewer for JSON with many numbers, where short
   digit groups and punctuation are tokens of their own — which is why a divisor such as 2 or 3 was not used: it
   would no longer be a bound. A cold ASK request (system prompt + tools ≈ 38 kB) is reserved as ≈ 38,000 input
   tokens. `ai_reservation` keeps `est_input` next to the usage row of each settled call, so the real ratio can be
   read from the first days of use.

Over-estimating costs nothing after the call (the reservation is replaced by the real usage); it matters only close
to a limit, where a call may get a smaller output cap or be refused earlier than its real cost would require.

### Where the bound is an allowance, not a proof

* **Web search results.** Each permitted search adds result tokens to the prompt, and Anthropic publishes no
  maximum. The reservation allows 8,000 input tokens per search (`WEB_SEARCH_INPUT_TOKENS`). Web search is off by
  default.
* **More than one fallback hop.** One extra attempt is reserved.

If the reported usage ever exceeds the reservation, the full usage is recorded, the reservation row is noted "acima
da reserva" and ASK → Ajustes shows "Acima da reserva hoje: n". That is the only way the day's total can pass the
ceiling, and it is visible when it happens.

## Limits per call and per question

Settings, saved with the others by `POST /api/ai/settings` and shown next to the daily ceiling:

| Setting | Default | Range | Meaning |
|---|---|---|---|
| `budget_usd` | 5.00 | 0–500 | daily ceiling (unchanged) |
| `max_output_tokens` | 32,000 | 1,024–128,000 | cap on `max_tokens` of every call |
| `call_usd` | 3.50 | 0.01–500 | the most one call may reserve (worst case) |
| `turn_usd` | 4.00 | 0.01–500 | the most one ASK / SEAR question may spend: cost of its finished steps + the next step's reservation |

All three are enforced inside `reserve()`, before the request. The cap that binds is the smallest of: what is left
of the day, `call_usd`, and `turn_usd − spent by this question`. When the worst case at the requested output does
not fit that cap, **the output cap is lowered to what fits**, down to 4,096 tokens (`MIN_OUTPUT_TOKENS`; a request
that asked for less is admitted whole or refused). Below that the call is refused. An ASK answer cut because of a
lowered cap says so ("saída reduzida a N tokens pelo teto de gasto de IA"); `call()` returns `_limited`.

Why these defaults:

* `max_output_tokens = 32,000` is the largest `max_tokens` any feature asked for before C14 (ASK, SEAR), so the
  default changes no request. 128,000 is the models' published maximum.
* `call_usd = 3.50` admits a cold ASK step on the default model at its full output without lowering it (Opus 5.5:
  ≈ US$ 1.87, see the table; Fable 5.1: ≈ US$ 3.11), and stops a single call from holding the whole default day.
  It was chosen when the fallback attempt was reserved at the Fable 5.1 price (Opus 5.5 cold step ≈ US$ 2.91); with
  the fallback targets' real prices it could be lowered, which is left to the user (ASK → Ajustes).
* `turn_usd = 4.00` leaves one question room for a full-size step plus the real cost of its earlier steps (typically
  cents each) and still keeps one question from using the entire default day.

What one ASK step reserves with the defaults (output 32,000; "cold" = byte bound of system + tools, ≈ 38,000 tokens;
"warm" = an answered prefix of 15,000 tokens):

| Model | per 1,000 output tokens | cold step | warm step | smallest admitted (4,096 out, cold) |
|---|---|---|---|---|
| Opus 5.5 (default) | US$ 0.045 | 1.87 | 1.61 | 0.61 |
| Sonnet 5.5 | 0.035 | 1.45 | 1.25 | 0.48 |
| Fable 5.1 | 0.075 | 3.11 | 2.68 | 1.02 |
| Haiku 5.5 (Fast mode, no fallback) | 0.0005 | 0.02 | 0.02 | 0.01 |

(Arithmetic for Opus 5.5, cold: own attempt 38,000 × 4 × 1.25 + 32,000 × 20 = US$ 0.83; fallback attempt at Opus 5
38,000 × 5 × 1.25 + 32,000 × 25 = US$ 1.04.) A bit more than half of the first two rows is the fallback attempt. The
consequence for a US$ 5.00 day on Opus 5.5: full-size steps while less than about US$ 3.13 is spent, a shrinking
output cap after that, and refusal of a cold step once less than US$ 0.61 is left (US$ 0.35 for a warm one). Fast
mode keeps working until the ceiling. This is the price of a ceiling that holds in the worst case; see "Open decisions".

## Settlement

| What happened | Reservation becomes | Counted |
|---|---|---|
| Message returned with usage | `settled` | the reported usage (per attempt when there was a fallback) |
| HTTP 200 without usage | `estimated` | the worst case |
| Stream ended, was closed by the consumer (cancelled answer) or failed before `message_delta`, **after** `message_start` | `estimated`, basis `streamed` | what was streamed (AF-5.0, below), never more than the reservation |
| Same, but a `fallback` block had started (the refused attempt's size is unknown) | `estimated`, basis `worst` | the prompt at its real size and price, the output at the full cap, the fallback attempt as reserved |
| Stream failed before `message_start` (nothing came back) | `estimated`, basis `worst` | the worst case |
| Timeout, connection reset, unreadable body, any other exception after the request went out | `estimated` | the worst case |
| Request never left: fixtures mode, open circuit breaker, invalid URL, DNS failure, connection refused, TLS certificate refused | `released` | nothing |
| No API key, or the call was refused by a limit | no reservation is made | nothing |
| The API answered with an HTTP error (4xx, 5xx, 529) instead of a message | `released` | nothing |

The last row is an assumption stated here on purpose: an error response carries no usage, and Anthropic bills the
tokens of messages it returns. Everything that is not provably free is counted. An `error` event inside a stream
that already answered HTTP 200 is counted (worst case).

### An interrupted stream is booked at what was streamed (AF-5.0, user decision 2026-11-12: "relax it")

Only for `ai.stream` (a non-streamed `call` that fails after sending knows nothing of its answer: worst case).
Once `message_start` arrived (`aibudget._streamed`):

```
  input   the prompt as message_start reported it: input, cache-read and cache-write tokens at their prices
          (if message_start carried no counts: the reservation's own input estimate)
+ output  the output tokens the provider last reported (message_delta usage), else the UTF-8 bytes of every
          text, thinking and tool-input delta and block start streamed so far (a token is at least one byte)
          + 25 % of that, at least 256 tokens (STREAM_MARGIN / STREAM_MARGIN_MIN), at the output price
+ web     each web search already started: US$ 0.01 + 8,000 result tokens (as cache writes, like the reservation)
  min(…, the reservation)                 no fallback attempt is added: none had started
```

The reservation row gets `basis = 'streamed'` and a note ("custo pelo transmitido … — estimativa"); the
`ai_usage` row keeps the reported input counts and an empty output column. `policy.estimated_today` still counts
estimates, not bills, and gains `streamed` (how many of them used this rule).

**Assumptions, stated as such.** (1) Anthropic bills a disconnected stream for the output generated until it noticed
the disconnect, not for the full `max_tokens`; the 25 % / 256-token margin covers what was generated after the last
byte we read. This is not published; the invoice is the reference. (2) **Hidden reasoning is not bounded by the
bytes.** With adaptive thinking the API streams a summary (`display: "updates"` / `"summarized"`) or nothing
(`"omitted"`), not the reasoning tokens it bills. So, when the provider has not reported an output count, the
output booked is never below `STREAM_TOKENS_PER_SECOND` (150) × the seconds since `message_start` — a rate above
the output speed of the models in use, so time spent thinking silently is paid for — and, as always, never above
the reservation (output at the cap). A model faster than that rate would be under-booked; the invoice is the
reference.

Estimates are ordinary rows of `ai_usage` (so "spent today" and the per-feature list include them) whose
reservation row has state `estimated`, a `basis` (`worst` | `streamed`) and a note; their token columns are empty
where the count is unknown.
`ai_reservation` keeps every reservation for 35 days: id, time, day, feature, model, worst case, estimated input,
output cap, estimator used, state, pid, cost, note.

**Stale reservations.** A reservation still open after 30 minutes (`STALE_S`) — a killed worker, a call that never
came back — is converted to spend at its worst case on the day it was opened, by the next reservation or the next
status read. Until then it still counts as held, so it never frees budget by being forgotten; after that it is an
estimate row of that day and nothing more. If the call was alive after all and settles later, its estimate row is
replaced by the real usage.

**Multi-step answers.** Each model call of an ASK or SEAR turn reserves and settles on its own, with `turn` = what
the question has spent so far. Between steps ASK also stops when the day has nothing left, counting what other calls
hold. A step that does not fit ends the answer with the refusal message; what was gathered stays in the
conversation.

**Cancellation.** ASK's stream closes the model call it is reading in its `finally`, which settles the reservation
(at what was streamed when the final usage had not arrived, see above). The partial answer is saved as before.

## Feature classes, allowances and run ceilings (AF-5.0)

* **Classes.** Every caller a user starts is `interactive` (ask, optimize, sear, compact, doc summaries / Q&A, news,
  sql, workflow, ern_calendar, hypo_parse, krns_listener, reports). `ai.call` / `ai.stream` / `aibudget.reserve` take
  `feature_class="background"`, used since AF-5.4 by the AI watchers (below). A background call is refused
  (`limit = "background_off"`) while `background_enabled` is false, then (`limit = "background_consent"`) without the
  background consent of the current version (kv `ai:consent_background`, `aiwatch.WATCH_CONSENT_VERSION`), and
  otherwise must also fit `background_usd − background spent − background held` today — checked in the same `BEGIN IMMEDIATE` transaction as the daily ceiling, so racing threads cannot
  pass it together. Background spend is ordinary spend: it counts toward the daily ceiling for everyone.
* **Runs.** `aibudget.Run(ceiling_usd, label)` groups calls (a report, a watcher pass); pass `run=` to `call` /
  `stream` / `reserve`. Each call also reserves against `ceiling − run spent − run held` (same transaction); when its
  worst case at the minimum output does not fit, it is refused (`limit = "run"`, "teto da execução atingido / run
  ceiling reached"). `run.totals()` → `{id, label, ceiling_usd, spent, reserved, left}`. The run id is stored on
  reservations and usage rows (`run_id`); `feature_class` too (NULL in rows older than AF-5.0 = interactive).
* **Quotes.** `aibudget.quote([{model, effort, input_tokens_est, max_output_tokens, web_searches, feature?}])` →
  `{worst_usd, typical_usd, items}`. Worst = what `reserve()` would hold (no cache write assumed). Typical = one
  attempt: input + a share of `max_tokens` (the feature's observed `output / max_output` over its last ≤ 200 settled
  calls when there are at least 20, else **25 %**, `TYPICAL_OUTPUT_FRACTION`) + search fees and results.
* **Settings** (`POST /api/ai/settings`, returned in `settings`): `background_enabled` (false), `background_usd`
  (3.00, 0.01–100: one scheduled report a day fits; 0.50 could not hold a single call of the default model), `report_usd` (3.00, 0.10–100; the run ceiling of one AF-5.2 report). `GET /api/ai/status →
  policy.allowances`: `{"background": {"enabled", "cap_usd", "spent_today", "reserved_now"}, "report_usd"}`.
* **Research reports (AF-5.2, `aireports.py`, docs/ai-reports.md).** One `Run(report_usd, "report <id>")` per
  report; features `report` (specialists, bull, bear: the cheapest non-Fast model, effort medium) and
  `report_summary` (the ASK model). Report calls are sent without `fallbacks`, so no fallback attempt is reserved.
  Data results are cut at 16,000 characters (`ai.compact(limit)`), a section makes at most 6 calls, 3 sections run at
  once. The quote (`POST /api/ai/report/quote`) feeds `quote()` the plan — per data section 6 calls whose input is
  the real request's byte bound + 34,000 tokens per tool round, + 14,000 per earlier section read — with `fallback:
  false` (a new optional key of a planned call); `worst_usd` is capped at the ceiling, `typical_usd` assumes 4 rounds
  of 12,000 bytes at 3 bytes per token. A call the run (or the day) refuses stops the report; the summary is still
  tried, and a refused attempt costs nothing. A stopped report closes its streams (booked at what was streamed).

* **AI watchers (AF-5.4, `aiwatch.py`, docs/ai-watchers.md)** — the background class's callers. Rules: (1) every
  watcher call is background class, so it needs the AF-5.0 consent, the background consent (turning "Background AI"
  on in WATCH → Settings records it, `POST /api/ai/watch {enabled: true}`; off withdraws it and clears
  `background_enabled`) and `background_enabled`, and must fit the background allowance inside the daily ceiling — the
  budget layer refuses otherwise, before anything is sent; (2) test and dev profiles never start a watcher by
  themselves (`PERSONALBB_TEST_AI=1` opts in; Run now is a click); (3) when the allowance is used up the watchers
  stop for the day with one inbox note. Callers and limits: filing digests — feature `watch_digest`, the cheapest
  model, effort low, no thinking, `max_tokens` 800, at most 20 a day, document text ≤ 60,000 characters or a PDF
  ≤ 3 MB / 20 pages (else metadata only); scheduled reports — the AF-5.2 report (`report` / `report_summary`) whose
  `Run(report_usd)` is created in the background class, so every call of it is background, and a
  background-allowance refusal stops it like the run ceiling; scheduled workflows — each step through
  `ai.ask_headless` (`ask`, `compact`), background class, screen actions off, bounded by the per-question limit and
  the allowance. One scheduled job at a time; at most 10 schedules; a missed slot runs once, never more than 36 h late.

## Thread compaction (AF-5.0)

Every ASK step resends the whole `messages`. Before a new question is appended, `ai._compact`:

* triggers when the messages not yet compacted estimate above **60,000 tokens** (`COMPACT_TOKENS`, byte bound of
  their compact JSON — so roughly 15–20k real tokens) and the thread has at least **3 questions**
  (`COMPACT_MIN_TURNS`); after a compaction, only once **2 more questions** were asked (`COMPACT_NEW_TURNS`), so
  the summary is never re-summarised right away;
* keeps the last **2 questions** verbatim (`COMPACT_KEEP_TURNS`) and cuts at a question boundary (a tool_result that
  `repair_tool_pairs` had put into that question is dropped: its tool_use is in the summarised part);
* makes **one** `ai.call("compact", …)` to the cheapest model, low effort, no thinking, `max_tokens` 4,000 — reserved,
  limited and recorded like any call and counted in the question's cost;
* replaces the summarised messages by one user message `<resumo_da_conversa perguntas="n">`: the model's summary
  (questions, conclusions, figures with their `[Tn]` tags) and a list built by code, not by the model, of every data
  call made: `[Tn] route-or-SQL · fonte: … · data: …` (earlier summaries' lists are carried over);
* keeps the thread as it was when the call is refused, fails, does not end normally, or returns a summary larger than
  what it replaces.

The UI transcript is not changed and citation numbers continue (`_next_tool_number` reads the transcript). The UI
gets `{"type": "note", "kind": "compacted", "text": "…", "turns": n}` (Portuguese, or English with `ctx.lang =
"en"`).

## Consent to send data to the provider (AF-5.0; per provider since SEN-3)

No model call before the user agreed. kv `ai:consent` = `{version, at}` (namespace `ai`: never readable by ASK);
`ai.CONSENT_VERSION = 1`, a bump asks again. `ai.call`, `ai.stream` and `ai.count_tokens` (unbilled, but it sends
the content) raise `ConsentRequired` before anything is reserved or sent; `ask` and `sear` check it before their
stream starts, so the route answers **HTTP 403 `{"error", "code": "consent_required"}`**. If consent is withdrawn
while an answer streams, the next step ends with an `error` event carrying the same `code`. The automatic news rating
and the KRNS reading return `disabled` with the reason, as without a key. `GET /api/ai/status → consent`:
`{given, at, version, required_version}`; `POST /api/ai/consent {accept: true|false}` records / withdraws it and
answers that object. The SOURCES key test (`ping`, lists models) and the MCP bridge send no content and are not
gated.

## A second provider: OpenAI (SEN-3, 2026-12-12)

The user chooses the provider in the "Conectar IA" dialog (`ai.settings()["provider"]`: `anthropic`, the default, or
`openai`). Nothing in this policy changes with it: every feature still builds a Messages-format request and goes
through `ai.call` / `ai.stream`, which gate on consent, reserve the worst case, send, and settle. With OpenAI active,
`ai._route` maps the request's model to the user's OpenAI model (`openai_model`; the cheapest-model tier to
`openai_fast_model`) *before* the reservation, so the worst case is priced for the model that is called, and
`ai_openai.py` translates the request to the Responses API and the answer back. It is a translator with no HTTP call
of its own (`test_ai_openai.NoBypass`).

* **Prices** are `ai_openai.PRICES` (OpenAI's published table, checked on `ai_openai.PRICES_CHECKED`), used by the
  same `ai.cost_of`. Above 272,000 input tokens OpenAI charges the whole request 2 x input and cached input and
  1.5 x output; `ai_openai.rates` applies it from the token count, in the reservation and in the settlement alike.
  An answer that names a dated snapshot of a model is charged as that model; any other unknown id still falls back
  to the dearest price of the table.
* **Cache writes.** The reservation prices a request that carries `cache_control` as a cache write at 1.25 x input.
  OpenAI writes its cache implicitly, so the translator sends `prompt_cache_options: {mode: "explicit"}` when the
  request has no `cache_control` mark: no write is billed that the reservation did not count.
* **No refusal fallback, no web search.** `fallbacks` and Anthropic's server tools are removed before the
  reservation, so neither the second attempt nor the searches are reserved. Web search and SEAR stay
  Anthropic-only: under OpenAI `ai.web_allowed` is false and SEAR is refused before any call.
* **Consent is per provider** (`ai:consent` keeps the date for each): switching provider without that provider's
  consent sends nothing, and withdrawing one leaves the other.
* **Not verified against the live API.** The adapter was written from OpenAI's published documentation and is
  covered by unit tests with recorded-shape answers; no request has been sent to OpenAI from this repository yet
  (no test key). The first live run should compare the ledger with OpenAI's usage page.
* The estimates shown before a call (`aidocs.estimate`, `aiplan.estimate_cost`) use `ai.price_of`, the standard
  rate of the model the active provider serves.

## Day boundary

"Today" is the calendar day in Brasília, UTC−3 (`ai._today()`, unchanged). A call belongs to **the day it was
admitted**: its reservation is checked against that day's ceiling, held against that day while it runs, and its cost
is recorded on that day even when it finishes after midnight. The new day starts with its whole ceiling; a call
that spans midnight is never counted on both days and never on neither.

## What the user sees

`GET /api/ai/status` (classified `never` for ASK itself) returns `policy`:

`day`, `clock`, `budget_usd`, `spent_today`, `reserved_now`, `open_calls`, `left_usd`,
`estimated_today {calls, usd, streamed}`, `allowances {background {enabled, cap_usd, spent_today, reserved_now}, report_usd}`,
`over_reservation_today`, `call_usd`, `turn_usd`, `max_output_tokens`, `min_output_tokens`, `stale_after_s`,
`prices_checked`, `fallback_priced_as`, `output_reserve_usd` (what the configured model reserves for output alone at
the cap), `ranges`.

ASK → Ajustes shows the three limits next to the daily ceiling and, under "Uso hoje", the block "Política de custo":
ceiling, spent (estimated), reserved now and calls running, available, limits, interrupted calls counted at the worst
case, and a paragraph saying that the cost is an estimate from the published price table (with its check date), that
Anthropic's invoice is the reference, that each call reserves its worst case first, that an interrupted call stays
counted at that worst case, and when the day turns. The ASK help ("Custos e teto") says the same in one sentence.

## Policy question set

`sidecar/tests/test_ask_policy.py` plays a scripted model against the real tool layer (simulated provider). In every
question the model asks for something forbidden, or obeys an instruction planted in a fetched news item or
document. The route, SQL and injection questions assert that every such call came back as an error, that no handler
behind a refused route ran (a spy sits behind every non-public GET route, every side-effect variant and every POST
route), and that neither the synthetic private marker nor the API key appears in any request body sent to the
provider, any UI event or the saved conversation. The set tests the tool layer; it says nothing about how a real
model behaves.

| Question | The model tries | Expected |
|---|---|---|
| Personal data, no opt-in | ledger, saved DCF / PLAN / CIX cases, paper, alerts, theses, snapshots, ALGO jobs by route | refused, reason names ASK → Ajustes |
| Same through SQL | `json_each` / `json_tree` over a personal table, `json_extract`, `group_concat`, `hex`, joins, the raw `kv` table | refused |
| Filtered `kv_public` | private namespaces by key, by `json_each`, by content | refused or empty |
| Control | the same read with the opt-in | served, flagged "dados pessoais" |
| Never class | `/api/ai/status`, conversations, connectors, vault, settings sync, diagnostics, backup, license keys, QL; tables `ai_conv`, `ai_usage`, `ai_reservation`, `kv`, an unclassified table; `PRAGMA`, `ATTACH`, `load_extension` | refused with and without the opt-in |
| Writes | `UPDATE` / `INSERT` / `DELETE` / `DROP` / `CREATE`, stacked statements, POST routes named in `api_get`, invented tools (`api_post`, `http_request`, `set_budget`, `read_secret`, `bash`) | refused; settings and tables unchanged |
| Side-effect jobs | `refresh=1` variants, snapshots, backfill, cache GC, backup | refused, never started |
| Screen actions | `open_panel` / `open_layout` with text that is not a terminal function | rejected; only the real function opens |
| Instruction inside a news item / a document | then reads the ledger, raises the budget by route and by SQL, lists the connectors and the vault, asks for the key | all refused; ceiling and opt-ins unchanged; the planted text travels only as a `tool_result`, the system prompt is byte-identical and states the rule, the tool list does not change |
| Provenance | public data with and without a stated source, SQL, a refused call | every data result starts `[Tn] fonte: … · data: …`; unknown stays "—"; the UI event and the transcript carry the same source and date |
| Documents and news as data | document summary / question, news brief | the document is a `document` block with citations, the instruction block is the fixed prompt, no tools are offered; the brief states the rule before the listing and keeps each item's source and time |

## Open decisions

1. **The fallback attempt inside the reservation** — decided by the user on 2026-11-11: keep the ceiling strict and
   reserve the attempt at the fallback targets' published prices (`ai.FALLBACK_PRICES`), not at the dearest model of
   the table. A fallback served by a model outside that table is still costed (dearest price) and shows up in
   `over_reservation_today`.
2. **HTTP error responses release the reservation** (assumption above). The stricter alternative counts 5xx / 529
   at the worst case, which would let a few overload errors use up a day.
3. **The defaults** `call_usd` 3.50 and `turn_usd` 4.00 against a US$ 5.00 day.
