# BI VIEW — the AI analyst view of an industry (`sectorai.py`)

`BI <INDUSTRY> VIEW` (also `VISAO`; the last tab of every industry dashboard, "Visão IA" / "AI View") adds what BI
lacked next to Bloomberg Intelligence: an analyst view per industry. It is written by the user's AI from numbered
public inputs, on a click, and checked in code before anything is shown. It is not published research and not a
recommendation.

It does not duplicate the other AI features of BI: the **AI brief** (`/api/ai/bi/brief`) is a markdown summary of
headlines; **AI Reports** (`AIRPT`) lists RPT reports on single companies. VIEW is a structured, per-industry view
(thesis, drivers, risks, catalysts, what to watch, valuation, sentiment) with a citation check on every item.

## Inputs (assembled in code; the model sees only these)

| id | what | source |
|---|---|---|
| `K` | the node's Key Data series: latest, change, z of the change against the series' own history, YoY (the nearest node with series when the node has none) | `bi_keydata` cache only; stale series refreshed in background |
| `H` | public research and news of the last 30 days: date, publisher, title, lead (300 chars) | `bi_feed` ("best" ranking) |
| `C` | member companies (top 15 by market cap): P/E, EV/EBITDA, P/B, DY, ROE, growth, margin, returns | TradingView screener via `bi.peers` (delayed) |
| `M` | the members' median P/E, EV/EBITDA, P/B and dividend yield against the node's **own recorded history**, with the terminal's reading | `sectorai:mult:<node>` daily snapshots |
| `P` | operating KPIs, guidance and events stated in the companies' own releases, each with its checked quote | `dockpi` readings (only companies already read in KPI / IFS) |
| `E` | dated events of the next 60 days: members' earnings and ex-dividend dates, publishers' schedules, economic calendar | screener rows, `bi._feed_events`, `bi._cal_rows` |
| `D` | M&A deals of the last 60 days where a member is a party | `mna.deals` |

The screener, deals and calendar run in parallel within 18 s; a source that fails is named in `errors` and the
others still show.

**Valuation against its own history.** No public source gives a sector's multiples history, so the worker keeps one:
each time the node's data is assembled, today's medians are stored (one snapshot a day, 400 kept). The reading is
computed here, never by the model: with at least 20 earlier snapshots, today's median at or above the 80th percentile
is *expensive* (for DY: *cheap*), at or below the 20th *cheap* (DY: *expensive*), otherwise *in line*; with fewer it is
*insufficient history*. History therefore starts the first time a node is opened, and the member list can change
between snapshots (the screener's industry), which the percentile does not adjust for.

## The model call

One call to `ai.cheapest_model()`, feature `"sector_view"`, effort low, 6,000 output tokens, closed JSON schema:
`thesis` (2–3 sentences), `drivers` (≤ 5, direction up / down / flat), `risks` (≤ 5), `catalysts` (≤ 6, `date` or
null), `watch` (≤ 6 indicators and why), `valuation` (stance, text), `sentiment` (0–100). Every item carries `ids`.

## The check (`verify`)

An item is dropped, and counted by reason, when:

| reason | rule |
|---|---|
| `no_id` / `unknown_id` | it cites nothing, or an id that is not an input |
| `number` | its text states a number that no cited input writes (Brazilian or US notation; input ids like `K3` are ignored) |
| `date` | a catalyst's date is not a date of a cited input |
| `kind` | the valuation cites a non-`M` input; a watch item cites neither `K` nor `P` |
| `stance` | the valuation stance is not the reading of the `M` inputs it cites |
| `range` | sentiment outside 0–100 |
| `empty` / `extra` | no text; beyond the list's limit |

The screen shows the numbers of the cited inputs (each id is a chip whose tooltip is the input line; a click scrolls
to the row of the data panel), never numbers from the model.

## Routes

- `GET /api/sectorai/<node>?lang=pt|en` — the data panel (`data.keydata`, `headlines`, `companies`, `multiples`,
  `kpis`, `kpi_table` (kpisector's table over the node's read companies), `events`, `deals`; every row has `ref`, its
  input id), `inputs`, `counts`, `errors`, the cached `view` (or null) and `ai.state` (`ready`, `missing`, `disabled`
  with `reason`, `running`). **Never calls the model.** It may fetch the screener, deals and calendar (cached) and
  writes today's multiples snapshot.
- `POST /api/sectorai/<node>` `{lang, estimate?, refresh?}` — `estimate: 1` returns `{model, tokens_est, usd_max,
  usd_typical, inputs}` for the exact request (`aibudget.estimate_input` + `aibudget.quote`, as `reserve` would hold
  it; plus `disabled` when key or consent is missing); nothing is sent. Without key or consent: `{disabled}`. With a
  cached view and no `refresh`: the cache (`cached: true`). Otherwise one model call, checked, stored and returned:
  `{view, kept, dropped, drops, model, model_label, cost, at, truncated, inputs, counts, personal, note}`.

## Storage

kv `sectorai:view:<node>:<lang>` (the checked view with the inputs as they were, model, cost, time) and
`sectorai:mult:<node>` (daily medians). When `P` inputs exist the view is built from the user's own choice of
companies read in KPI, so the namespace is personal for ASK (see the wiring note in the lead's report).

## Fixtures mode

`config.MODE == "fixtures"`: synthetic K, H, C, M (with a 60-day history that yields cheap / in line / expensive /
insufficient), dockpi's fixture companies as `P`, and events; `POST` returns a synthetic answer with one bad item of
each common kind, run through the same `verify`. No network, no key, no model, cost 0.

## UI

`apps/desktop/src/functions/bisectorai.ts` (page), `bisectorai-core.ts` (pure helpers, `tests/bisectorai.test.ts`),
`bisectorai.css` (tokens only). "✦ Gerar visão do setor" asks for the estimate first and shows the tokens and the cost
ceiling with Confirm / Cancel; "Atualizar" does the same and regenerates. The view shows its age, model, cost, items
kept and dropped by reason, and "gerado por IA a partir de fontes públicas; não é recomendação". Without key or
consent the data panel is shown alone with a link to ASK's settings.
