# AI flows: planner, recoverable executor and the three reference flows (PBB-05/06/07/08)

Code: `sidecar/src/personalbb_worker/aiplan.py` (planner, executor, flows), `thesis.py` (thesis reviews),
`askflows.py` (the ready-made ASK workflows that mirror the flows). Tests: `test_aiplan.py`, `test_thesis_review.py`,
`test_askflows.py`. Stdlib only.

## Rules every flow keeps

- **Permission boundary.** `allow_portfolio` comes from `ai.settings()` (via `capabilities.effective_allow_portfolio`).
  An explicit argument can only *narrow* it (`False`), never grant `True` when the setting is off. A caller-supplied
  executor never widens a flow either: the flow runs with the narrower of the two.
- **Every data step goes through `ai.api_get`** (contract-stamped, lenient mode), so `ai_exposure`'s policy and
  redaction apply exactly as for the model's own `api_get` tool. Before every call — even with a test stand-in fetch —
  the executor runs `ai.route_allowed(route, {}, allow_portfolio)`; a refused route is a `permission` failure, never a
  call.
- **Missing data is missing.** A value that is absent, `None`, non-finite or not a number produces no fact; expected
  facts that are missing are listed in `uncertainties` (`missing_field`), failed steps as `missing`, stale / partial
  contract metadata as `stale` / `partial`. Nothing is coerced to 0.
- **Provenance.** Every extracted number is `{label, value, unit, currency, asof, source, route}`.
- **No HTTP surface.** `aiplan.ROUTES_GET` / `ROUTES_POST` are empty on purpose: the module is called in process (ASK,
  tests). Only `thesis.py` adds routes (below).

## Planner — `build_plan(prompt, *, allow_portfolio=None, lang="pt", ctx=None)`

Deterministic (no model call). Returns:

```
{flow, objective{pt,en}, goal, assets[], markets[], horizon{label,days}|None, currency, thesis_id, allow_portfolio,
 personal_mode, steps[{id, block, title{pt,en}, capability_id, route, required, command, personal, status
 (pending|blocked), availability}], needed_sources[], availability{can_run, partial, blocked, alternatives},
 expected_panels[{command, group, label}], limitations[], clarifications_needed[{field, question{pt,en}}],
 estimated_cost_usd, rules}
```

- **Intent**: `thesis_review` (tese/thesis/invalidação, or `ctx.thesis_id`) › `start_of_day` (bom dia, início do dia,
  o que mudou…) › `company_analysis` (análise, valuation, DCF… or any ticker) › `macro_monitor` (juros, inflação,
  Copom…) › `custom` (capabilities.retrieve picks up to 6 steps). `ctx.flow` forces one.
- **Assets**: B3 codes (`PETR4`), suffixed (`AAPL.US`, `BTC-USD.CRYPTO`, `.SA` dropped), `$AAPL` → `AAPL.US`, then
  `ctx.ticker` / `ctx.tickers`. Horizon: `6 meses`, `3 anos`, `90 dias`, `1y`, `YTD` (or `ctx.horizon`). Currency:
  BRL/reais/R$, USD/dólar/US$ (or `ctx.currency`).
- **Clarifications — only when the answer changes the result**: no ticker for a company analysis; no horizon when
  comparing performance; BRL and USD assets mixed without a currency (performance / comparison / valuation); no thesis
  number for a thesis review (only when the opt-in is on — otherwise the limitation explains why it cannot run); a
  `custom` prompt with no ticker and no matching capability (`goal`). A single-asset valuation never asks for a horizon.
- **Availability**: `capabilities.resolve_availability(cap_ids, market=…, horizon_days=…)`; a step is `blocked` when its
  capability is blocked or `ai.route_allowed` refuses the route. Partial / blocking issues become `limitations`.
- **Cost**: `estimated_cost_usd` = runnable steps × (6 000 in + 400 out tokens) + a synthesis (4 000 in + 1 200 out) at
  the configured model's `ai.PRICES`. An estimate, not a budget.

## Recoverable executor — `RecoverableExecutor`

```python
ex = RecoverableExecutor(allow_portfolio=None, max_calls=12, max_retries=1, budget_cap_usd=None, fetch=None)
state = ex.run(steps)              # never raises for a step failure
ex.retry_failed(state)             # re-runs ONLY state["failed"]; completed steps are kept
```

- **Step cache**: `step_cache[json([canonical_route, allow_portfolio])]`; query order does not matter
  (`/api/x?b=2&a=1` ≡ `/api/x?a=1&b=2`). A repeated route — in the same run, a later run or a retry — is served from the
  cache (`from_cache: True`, counted in `cache_hits`, no call).
- **Limits**: `max_calls` counts real fetch attempts (retries included); over it a step fails as `max_calls`.
  `budget_cap_usd` is checked against the estimated model cost of reading each step's result (`ai.compact` size); over it
  a step fails as `budget`. `max_retries` applies to **transient** failures only (`OSError`, timeouts, connection,
  `Busy`/`HTTPError`/`URLError`); `PermissionError`, `ValueError`, `LookupError` are not retried.
- **Cancellation**: `admission.current_token().cancelled` is checked before each step and each attempt; an
  `admission.Cancelled` raised by the fetch counts the same. The remaining steps go to `failed` with kind `cancelled`,
  `state["cancelled"] = True`, `stopped = "cancelled"`.
- **plan_state**: `{steps, order, completed{id: {route, data, meta{asof, source, currency, unit, stale, partial},
  facts[], missing[], attempts, from_cache}}, failed{id: {route, block, required, kind, error, transient, attempts}},
  cancelled, stopped, calls, cache_hits, estimated_cost_usd}`. Failure kinds: `permission`, `not_found`, `invalid`,
  `transient`, `error`, `max_calls`, `budget`, `cancelled`.
- `retry_failed(state)` resets the call counter (the user asked for it), keeps the spent budget, clears
  `cancelled` and runs the failed steps in their original order.

## PBB-05 — company analysis: `company_analysis_blocks(ticker, *, allow_portfolio=None, executor=None)`

| block | steps (route) | command |
|---|---|---|
| profile | `/api/security/<T>` (required) | DESC |
| financials | `/api/fin/<T>` | FIN |
| peers | `/api/comps/<T>` | COMP |
| valuation | `/api/dcf/<T>`, `/api/wacc/<T>` | DCF, WACC |
| scores | `/api/fscore/<T>?years=1` | SCORE |
| docs_news | `/api/docs/<T>`, `/api/nsig/<T>` | DOCS, NSIG |

Each block: `{title, status (ok|partial|failed), steps, facts, data, sources[{route, asof, source, stale, partial}],
errors}`. The result adds `uncertainties`, `partial`, `failed_blocks`, `plan_state` (for `retry_failed`) and the
workspace template `DESC, FIN, COMP, DCF, SCORE, DOCS` linked in group `A`. A failing block never empties the
analysis. Extracted facts: DCF value per share / upside / price, WACC and cost of equity when present, Piotroski F,
Altman Z, Beneish M, and counts of filings / news / peers.

`builtin-company` (askflows) mirrors it: profile → scores → financials & peers → valuation (DCF, WACC, FFLD, DCFMC) →
filings & news → synthesis with an "Uncertainties" section and `open_workspace` of the six panels in group A. Every
data step asks for the route and date of each number.

## PBB-06 — start of day: `start_of_day_blocks(*, allow_portfolio=None, tickers=None, executor=None)`

- **Opt-in on**: `/api/home` (portfolio, alerts, calendar) + `/api/argos?evidence=0` (theses needing attention) +
  `/api/gmm`, `/api/wei`. `attention[]` lists ARGOS theses at level alert/watch, SALT triggers and high-importance
  filings since the last visit, upcoming earnings and today's importance-3 economic events.
- **Opt-in off (or `allow_portfolio=False`)**: ONLY `/api/gmm`, `/api/wei`, `/api/calendar`, `/api/news` (plus
  `/api/news?ticker=` for up to 3 tickers the user named). Never `/api/home`, `/api/argos`, `/api/ledger`, watch lists
  or theses. Result: `personal_mode: False` and `note{pt,en}` explaining that the personal part needs portfolio access
  in ASK → Settings.
- `verify_followup_route(route, *, allow_portfolio, executor=None)` checks (and with an executor, fetches) a follow-up
  fact under the **same** boundary as the run: pass the run's own mode, so a public run's verification stays public
  even when the setting is on. Returns `{route, allow_portfolio, allowed, reason[, result, error]}`.

`builtin-start-of-day` names only the public routes; its last step describes the personal part as conditional on the
opt-in without naming a personal route (ai_exposure refuses it anyway when the opt-in is off).

## PBB-07 — thesis review

`thesis_review_blocks(thesis_id, *, allow_portfolio=None, executor=None)` — without the opt-in returns
`{blocked: True, requires_portfolio: True, note}` and reads nothing. With it: `/api/tese/<id>` (required),
`/api/argos?evidence=0` (deterministic signals of this thesis), `/api/argos/<id>` (stored AI check),
`/api/deci?thesis=<id>&prices=0`, then `/api/docs/<ticker>` and `/api/news?ticker=<ticker>`. Three parts, never mixed:

1. `calculable_invalidation` — `thesis.build_calculable_invalidation(card, price_data=None, signals=None)`: zero AI.
   Checks `inval_price` (triggered/ok/unknown/not_set, by side), `target` (reached/ok/…), `horizon` (expired/ok, days),
   `catalysts` (overdue ones not marked done), plus ARGOS deterministic signals passed through. Verdict:
   `invalidation_triggered` › `target_reached` › `attention` › `unknown` › `intact`. No price ⇒ `unknown`, value `None`.
2. `textual_evidence` — the user's own invalidation text (`user_condition`), filings and news, each with title, date,
   url, source and route.
3. `ai_interpretation` — the stored ARGOS check, labelled `thesis.AI_LABEL`, or `None`.

`requires_confirmation` is always `True`; the flow never saves or applies anything.

### Storage and confirmation gate (`thesis.py`)

Table `thesis_review(id TEXT PK, thesis_id, created_at, calculable_invalidation, textual_evidence, ai_interpretation,
proposed_change, sources, status DEFAULT 'pending', applied_at)` + `ix_thesis_review_thesis`. Deleting a thesis deletes
its reviews.

- `save_review(thesis_id, *, calculable_invalidation, textual_evidence, ai_interpretation, proposed_change, sources)` —
  validates the thesis, stores a `pending` review with a 16-hex id. **Never writes the `thesis`, `decision` or SALT
  tables.** `proposed_change` may only hold `status`, `target`, `inval_price`, `inval_text`, `conviction`,
  `decision_note`, `decision_action`, validated with the same rules as an edit (levels vs side, conviction 1–5).
- `apply_review(thesis_id, review_id, *, confirm=False)` — `confirm is True` or
  `ValueError("confirmação explícita obrigatória / explicit confirmation required")`. Re-validates the proposal against
  the thesis as it is now, then in ONE transaction: claims the review (`pending` → `applied`, so no double apply),
  updates the fields, changes the status like `op status` (exit price frozen on close), and with a `decision_note` adds
  a DECI decision linked to the thesis (`decision_action`, default `manter`). SALT rules follow after the commit.
- Routes: `GET /api/tese/<id>/reviews` → `{items}`; `POST /api/tese/<id>/review` (the calculable part is **recomputed
  server-side** from the thesis card; a posted one is ignored); `POST /api/tese/<id>/review/<rev_id>/apply {confirm:
  true}` (only the JSON literal `true` confirms).

`builtin-thesis-review` is the only ready-made workflow with `requires_portfolio: True` (`askflows.REQUIRES_PORTFOLIO`,
shown in `listing()`; `askflows.blocked_reason(wid)` says why it cannot run without the opt-in). Its steps name personal
routes that are open only with the opt-in, propose a change without applying it, and point to TESE for the
confirmation.

## Integration notes (lead)

- `ai_exposure.ROUTES`: classify `^/api/tese/(\d+)/reviews$` as PERSONAL (like `/api/tese/(\d+)`); `TABLES`:
  `thesis_review` PERSONAL. The two POST routes need no AI class (POST is never available to the model).
- `schema.CATALOGUE`: table `thesis_review` and index `ix_thesis_review_thesis` (module `thesis`).
- `test_thesis_decisions.RoutesTest.test_route_patterns_and_docstrings` pins `thesis.ROUTES_POST` to `^/api/tese$`; it
  needs the two new POST patterns.
- `aiworkflows.run` can call `askflows.blocked_reason(id)` to refuse `builtin-thesis-review` up front when the opt-in
  is off (today the routes are refused one by one by ai_exposure).
