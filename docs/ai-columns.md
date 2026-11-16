# Plain-English columns (AF-5.3): formula columns for the W monitor

Contract between the worker and the UI, written by the lead of session "ai-first" on 2026-11-16. The user describes
a column in words ("net debt over EBITDA", "upside to the consensus target", "dividend yield minus the Selic"); one
cheap model call turns it into a **formula over the fields the monitor already has**; the worker checks the formula
on real rows and shows a preview; the user saves it. From then on the column is computed by the worker like any
other: refreshing it never calls the model.

Scope of this version: **formula columns in W**. Judgement columns (a model call per row, e.g. "management tone")
and columns in the screeners are not built here.

Rules:

- The model writes a formula, never code: a small arithmetic grammar parsed by the worker (no `eval`).
- The model sees only the field catalogue (keys, names, kinds) and the user's words — no tickers of the list, no
  values. The preview is computed by the worker after the call.
- A formula column is a saved definition of the user: class **personal** for the assistant's data tools.
- One call to the cheapest model per draft (feature `column`, interactive class, consent required); nothing is saved
  until the user clicks Save. The user can also type or edit a formula by hand, with no model call.

## 1. Formula

```
expr  := term (("+" | "-") term)*
term  := unary (("*" | "/") unary)*
unary := "-" unary | power
power := atom ("^" unary)?
atom  := NUMBER | FIELD | NAME "(" expr ("," expr)* ")" | "(" expr ")"
```

`FIELD` is a key of the monitor's catalogue (`GET /api/monitor/fields`) whose kind is numeric (not text, date or
spark). Functions: `ABS(x)`, `MIN(a, b, …)`, `MAX(a, b, …)`, `IF(a, b, c)` (b when a > 0, else c),
`NZ(x, d)` (d when x is missing). A missing operand makes the result missing (never zero) except through `NZ`;
division by zero is missing. At most 200 characters, 40 tokens, depth 8.

## 2. Worker (`sidecar/src/personalbb_worker/aicolumns.py`)

Table `monitor_formula` (`id` 16 hex, `name`, `formula`, `kind`, `decimals`, `text` — the user's words, nullable —,
`created`, `updated`), in `schema.CATALOGUE`, **personal** in `ai_exposure.TABLES`. At most 60.

| Route | Class for the model | Body / answer |
|---|---|---|
| `GET /api/monitor/formulas` | personal | `{ items: [Column], max: 60 }` |
| `POST /api/monitor/formulas/check` | — | `{ formula, tickers?: [..≤30] }` → `{ ok, formula (normalised), fields: [keys used], error?, preview: [{ticker, value}] }` — no model call |
| `POST /api/ai/column` | — | `{ text ≤ 300, lang?, tickers?: [..≤30] }` → `Draft` — one model call |
| `POST /api/monitor/formulas` | — | `{ name, formula, kind, decimals?, text?, id? }` → `Column` (new or update) |
| `POST /api/monitor/formulas/<id>/delete` | — | `{ ok: true }` |

```jsonc
Column = { "id": "…", "name": "Net debt / EBITDA", "formula": "net_debt / ebitda", "kind": "ratio|pct|money|number|price",
           "decimals": 2, "text": "net debt over ebitda", "fields": ["net_debt", "ebitda"], "created": "…", "updated": "…" }

Draft  = { "ok": true, "name": "…", "formula": "…", "kind": "…", "decimals": 2, "explanation": "one line",
           "fields": [...], "preview": [{ "ticker": "PETR4", "value": 1.21 }, …], "cost": 0.0004 }
       | { "ok": false, "reason": "what is missing, in the user's language", "nearest": ["field keys that come close"], "cost": 0.0004 }
```

`GET /api/monitor` takes `formulas=<id>,<id>` beside `fields=`: each row gets `f_<id>` with the value (or null), and
the worker fetches the fields the formulas use even when they are not shown. `GET /api/monitor/fields` is unchanged.
`kind` uses the catalogue's kinds so the UI formats a formula column like a built-in one (`pct` values are in
percent).

## 3. UI (W in `functions/launchpad.ts`)

- In the columns popover of W: a section "Formula columns" listing the saved ones (tick to show in this list, edit,
  delete) and an "Add a column in plain words" row: a text field + Create. The draft shows the name, the formula in
  the fields' own names, the explanation and the preview values for the list's first tickers, with **Save**,
  "Edit formula" (a field checked live through `/formulas/check`) and Cancel. A draft that cannot be built shows the
  reason and the nearest fields.
- A shown formula column behaves like any column (sort, export, order, the 14-column limit) and carries a small mark
  in its header; the header's tooltip shows the formula.
- Consent missing → the shared consent line.

## 4. Not in this version

Judgement columns; formula columns in XSCR / TSCR / GEQS; time-series functions (growth, averages over periods);
account sync of saved formulas.

## Clarifications (worker)

Written by the worker agent on 2026-11-16; binding for the UI like the sections above.

- **Units.** A formula's value has the units of the fields it reads: `pct` fields (`r1d`, `dy`, `roe`, `target_upside`…)
  are **fractions** (0.05 = 5 %), exactly as `/api/monitor` returns them and as W formats them with `format.pct` (× 100).
  A `pct` formula column is therefore a fraction too, and the UI formats it like a built-in `pct` column. ("pct values
  are in percent" above means: shown as a percentage.)
- **Kinds.** Stored `kind` is one of `number | pct | multiple | money | price | count` (the catalogue's kinds plus
  `number`, a plain number shown with `decimals`). `ratio` is accepted on input as an alias and stored as `multiple`.
  `decimals` is an integer 0–6 (default 2).
- **Numeric fields.** Every catalogue entry whose kind is not `text`, `date` or `spark` (23 today: `last chg r1d r1m
  rytd volume market_cap traded ev pe pvp ev_ebitda ev_revenue dy roe roic gross_margin ebitda_margin net_margin
  net_debt_ebitda target_mean target_upside n_analysts`). FactSet `fs_*` columns are merged in the browser and are not
  available to formulas. There is no `net_debt` or `ebitda` field: the example in §2 would be `net_debt_ebitda`.
- **Grammar details.** Case-insensitive; numbers use a dot (`0.5`, `.5`, `1e9`; no `1,5`: the comma separates
  arguments). `MIN`/`MAX` take at least 2 arguments. `IF` evaluates only the chosen branch (a missing value in the
  other branch does not matter); a missing condition gives missing. A formula must use at least one field. Limits:
  200 characters (after trimming), 40 tokens, 8 nested parentheses (grouping and function parentheses both count; a
  long `a + b + c …` chain is not "depth"). Overflow, `0 ^ -1` and non-real powers (`(-8) ^ 0.5`) are missing.
- **Normalised text.** Fields lower-case, functions upper-case, one space around binary operators, `, ` between
  arguments, numbers in their shortest form (`0.50` → `0.5`, `1e2` → `100`), and only the parentheses precedence needs
  (`(a/b)-1` → `a / b - 1`; `a - (b - c)` keeps its parentheses). Saved formulas are stored normalised.
- **Errors.** Messages are "caractere N: … / character N: …" (N 1-based) plus what was expected. `check` answers HTTP
  200 with `{ok: false, formula (as sent), fields: [], error, pos, nearest, preview: []}`: `pos` is the **0-based**
  index into the trimmed formula (a JS string index for the caret; `null` when the error concerns the whole formula —
  empty, too long is at 200, no field used), `nearest` the close field keys for an unknown or non-numeric field.
  `POST /api/monitor/formulas` with a bad formula is an HTTP 400 with the same message.
- **Routes.** `POST /api/monitor/formulas` with `id` updates only the keys present in the body; without `id`, `name`
  and `formula` are required and `kind` defaults to `number`. Unknown id → 404-style LookupError (HTTP 400 with
  "coluna não encontrada"). `GET /api/monitor/formulas` lists oldest first. Tickers in `check` / the draft: a list
  (or comma/space-separated string), upper-cased, invalid ones dropped, the first 30 kept; the preview has one item per
  ticker in that order (`value: null` for an error row or a missing input).
- **Draft.** One call to `ai.cheapest_model()` at low effort, no thinking, structured output
  (`output_config.format` json_schema; forced `tool_choice` is refused by current models), output cap 800 tokens,
  feature `column` (interactive). The draft answer adds `model` beside `cost`. If the model's formula does not parse,
  the worker retries **once**, sending the parser's message, only when the first call cost < US$ 0.005 (≈ 50 k input
  tokens on Haiku 5.5; a normal draft costs ≈ US$ 0.0002); otherwise, or when the retry also fails, the draft is
  `ok: false` with `reason` = "a fórmula da IA não é válida: <parser message>" and the parser's `nearest`. A refusal or
  an unreadable answer is `ok: false` with a fixed reason and `nearest: []`. Consent missing → HTTP 403
  `{code: "consent_required"}` before anything is sent; text empty or > 300 characters → HTTP 400. `name` falls back
  to the user's words (≤ 60), an invalid `kind` to `number`, invalid `decimals` to 2. `nearest` keeps only real numeric
  keys.
- **`/api/monitor?formulas=`.** Ids are comma-separated; unknown or malformed ids are ignored (no `f_` key). Inputs the
  formulas need are added to the one `monitorfields.extras` call and removed from the rows again unless they are also
  in `fields=`; the 14-column limit applies to columns the UI shows, not to formula inputs (the worker has no cap on
  `fields=`). Error rows and a saved formula that no longer parses (a field gone from the catalogue) give `null`.
  Values (here and in previews) are rounded to 12 significant digits (`0.19999999999999996` → `0.2`).
  **Non-B3 rows** (`AAPL.US`, crypto, `IBOV.IDX`, `^…`): `extras` covers B3 tickers only, so a formula that reads any
  fundamentals / list field is `null` there; one that reads only `last chg r1d r1m rytd volume` works on every row.
- **Assistant exposure.** `monitor_formula` and `GET /api/monitor/formulas` are personal. `GET /api/monitor` became
  personal with a `PUBLIC_WHEN` exception (`formulas` absent or empty) and a `PUBLIC_WHEN_REASON`, like FFLD
  `cases=1` (saved DCF cases) and XSCR `tickers=`: without the ASK opt-in a call naming formulas is refused with a
  reason, the public form stays listed and callable. `/api/monitor` is not a contracted route (`manifest.FLOWS`), so
  no contract changed. `POST /api/ai/column` is in the stream lane (every POST under `/api/ai/`, like Optimize); the
  `/api/monitor/formulas*` POSTs are in the general lane.

## 5. Clarifications (UI)

Written by the UI sub-agent (af5-columns-ui) on 2026-11-16; no JSON shape changed.

- **Where a list's ticked formula columns live.** In the same array as its ticked fields (`pbb.watch.cols`, per list id),
  as the row key `f_<id>` (16 hex), in the order ticked. So the 14-column limit, the column order, `PER_LIST_KEYS`
  (rename / move / delete of a list) and the account sync of that key follow with no new storage key. The request is
  `fields=<non-formula keys>&formulas=<ids of the ticked ones>`; a key whose formula no longer exists is dropped from the
  selection (silently) at the next paint and when the Columns popover opens. If `GET /api/monitor/formulas` fails or does
  not exist (older worker) the section is hidden and the ticked keys are kept untouched.
- **Formatting by `kind`** (confirmed by the worker clarifications): `pct` -> `pct(x)` (a fraction, shown x100, like the
  built-in columns); `multiple` (`ratio` accepted as an alias) -> `1.21x`; `money` -> compact (`1,2 bi`); `number`,
  `price`, `count` -> `num(x, decimals)`. See `fmtFx` in `functions/wformula.ts`.
- **Check errors.** On `ok: false` the card shows `error`, the `nearest` keys as chips (insert into the editor) and moves
  the caret to `pos`.
- **Hand-written formulas** have no model call to give a `kind`/`decimals`, so the card has a Format row (kind + 0-4
  decimals) used for the preview and sent on Save (default: number, 2).
- **Unusable fields.** The key list in the editor and the "nearest" chips use the catalogue's numeric kinds
  (not text, date or spark); FactSet fields are not in it.
- **Header.** `fx` mark = a `.fx-mark` text span added to the header whose tooltip is `name = formula` (second line:
  the formula with the fields' names in the UI language). Export/CSV header = the column's name; values are the raw numbers.
- **Preview** in the card shows the first 6 rows of `preview` and "n of m have a value" over all rows returned.
- **Saved while the list already has 14 columns**: the column is saved but not ticked (a toast says so).
