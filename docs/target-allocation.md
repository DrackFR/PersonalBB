# ALOC — target allocation / model portfolio (scope, 2026-11-16)

Status: **F2 + F3 built 2026-12-03 on `wip/rms`** (worker `allocation.py`, UI `ALOC` in `functions/aloc.ts`, tests
`test_allocation.py` / `aloc-core.test.ts`); F1, F4, F5 not started. Decisions Q1–Q5 are recorded at the end; "As
built" below is what differs from the original proposal. Written after the user asked whether ASK can build a
portfolio from an allocation such as 40% Ações / 30% Renda Fixa (IPCA+ & Pré) / 10% Dólar / 10% Bitcoin / 10%
Oportunidades (CDB liq. diária).

## Problem

Today ASK can *describe* such a portfolio (screens, PORTOPT inside a bucket, PLAN MIX, a `show_table`), but:

1. there is no object that stores "class → target %" (or "asset → target %"), so nothing tracks drift or proposes a
   rebalance;
2. ASK is read-only (ai.py: POST routes are never reachable from the model), so its proposal dies with the answer;
3. the LEDGER only knows tickers; it has no asset class per position, and fixed income held outside B3 (Tesouro
   Direto titles, CDBs) has no price route in `markets.route()`, so those positions cannot be marked.

## Proposal

### 1. Data model (worker, new module `allocation.py`)

- Table `alloc_model` (id, name, base_currency, created_at, updated_at, note) and `alloc_sleeve` (model_id, sleeve,
  target_pct, band_pct, sort) and `alloc_member` (model_id, sleeve, ticker, weight_in_sleeve, method).
  - **Sleeve** = user-named bucket ("Ações", "Renda Fixa", "Dólar", "Bitcoin", "Oportunidades"); targets sum to 100.
  - **Members** optional: a sleeve can be class-only (track by class) or hold tickers with weights; `method` =
    `FIXED` | `EW` | `MINVAR` | `RP` | `MAXSHARPE` (PORTOPT methods recomputed on demand, never silently).
  - `band_pct` = tolerance before a sleeve is flagged (absolute p.p., default 5 — decision Q3).
- Table `alloc_tag` (ticker → sleeve, per model): maps existing LEDGER positions to sleeves. Untagged positions show
  as "Não classificado" — never guessed silently. A suggested default from DESC class (equity/ETF/crypto/USD) is
  shown pre-filled for the user to confirm.
- Registries: `schema.CATALOGUE`, `ai_exposure.TABLES` = **personal** (user-written + ledger-derived), new GET routes
  in `ai_exposure.ROUTES` = personal, contracted routes in `manifest.FLOWS`.

### 2. Routes

| Route | Purpose |
|---|---|
| `GET /api/alloc` | list models |
| `GET /api/alloc/<id>` | model + current vs target per sleeve (BRL, PTAX like LEDGER totals), drift, out-of-band flags |
| `GET /api/alloc/<id>/rebalance?cash=&mode=` | trade list to reach target: `mode=contrib` (new money only, no sells — the usual BR case, avoids IR on sales), `mode=full` (buy + sell); rounds to lots (B3 lot 1 for fractional / 100 standard — reuse optimiser lot helper), shows est. IR on sells (15%/20% swing rules out of scope v1: flag only) |
| `GET /api/alloc/<id>/backtest` | the model's historical behaviour via BTST/PLAN MIX machinery (monthly rebalance), vs CDI and IBOV |
| `POST /api/alloc` | `op` = create / update / delete / duplicate / tag / recalc (UI only; never reachable from ASK) |

### 3. ASK integration — propose, user saves

Same pattern as `propose_memory` / `build_panel`: a new output tool **`propose_allocation`** whose input is the
model (sleeves, targets, optional members). The UI renders it as a card with **Salvar como modelo / Editar /
Descartar**; nothing is saved by the model. Limits: 1 per answer, validated by the worker (targets sum to 100 ±0.01,
tickers resolve via `markets.route()` or are marked "sem preço"). System-prompt note: the proposal is the user's
allocation turned into instruments, not advice. With the portfolio opt-in off, ASK may still propose a model but not
read drift (personal routes refused as today).

### 4. UI — function `ALOC` (alias `ALLOC`, free as a command; `ALLOC` in funds.ts is only a constant)

- **Modelo** tab: sleeves with target %, band, members; donut target vs current.
- **Drift** tab: table sleeve → target, current, diff p.p., diff R$, flag; per-position tagging.
- **Rebalancear** tab: cash to invest → trade list (ticker, qty, R$), copy/export CSV. Read-only: never writes the
  LEDGER (decision Q4).
- Two themes via tokens.css and kit classes (docs/ui-design-system.md).

### 5. Marking fixed income and cash-like sleeves (the hard part)

- **Tesouro Direto**: add a ticker form (e.g. `TD:IPCA+2035`, `TD:PRE2029`) routed to `brapi_tesouro` / the BOND
  DU/252 engine (already matches published PU to the cent, BACKLOG #6) so LEDGER, PERF and ALOC can price them.
- **CDB / LCI / caixa**: no market feed exists. v1: a manual "CDI-linked" instrument (`CDI:<pct>` e.g. `CDI:100`)
  accrued daily from SGS 12 from the purchase date; no credit/FGC modelling.
- **Bitcoin**: `BTC-BRL.CRYPTO` / `BTC-USD.CRYPTO` already route; USD sleeve via ETF (IVVB11 is equity — note) or a
  `USD` cash position converted at PTAX.
- This part touches `markets.py`, `ledger.positions()` and PERF; it is useful on its own and could ship first.

## Phasing

1. **F1 — instruments**: `TD:` and `CDI:` routes + LEDGER/PERF valuation; tests against published PUs.
2. **F2 — model + drift**: tables, GET routes, `ALOC` Modelo/Drift tabs, tagging.
3. **F3 — rebalance**: contrib/full trade list, lots, IR flag.
4. **F4 — ASK**: `propose_allocation` card + prompt note; workflow "monte uma carteira com esta alocação".
5. **F5 — backtest/plan**: reuse BTST/PLAN MIX for the saved model.

No new dependency needed (stdlib; PORTOPT already exists).

## As built (F2 + F3, 2026-12-03)

- Tables `alloc_model` (+ `account`: one LEDGER account or NULL = all), `alloc_sleeve` (name, optional `asset_class`,
  target, band, method, `opt_window`, `computed_at`), `alloc_member` (sleeve, ticker, weight), `alloc_tag` (model,
  ticker → sleeve, or NULL = excluded from the model) and `alloc_target_log` (one snapshot of the targets per change;
  feeds the history table and `allocation.target_weights()` for RMST's weight panel). Created lazily on first use.
- Valuation = `ledger.positions()` (the PORT numbers: last stored close, other currencies at PTAX). Ledger cash is
  outside the model. Positions with no price (Tesouro/CDB until F1, crypto when the price is not stored) are listed
  as "sem preço" and left out of the total; `?refresh=1` fetches prices through the worker's normal price path.
- Membership: a position counts in a sleeve when it is a member or tagged there; otherwise it is "Não classificado"
  (target 0 %, counted in the total, never traded) with a suggestion when exactly one sleeve has its class.
- Weights: FIXED and EW computed live; MINVAR / RP / MAXSHARPE come from PORTOPT and are stored, recomputed only on an
  explicit "Recalcular" (the sleeve shows "recalcular" when members change). Member band = sleeve band × member weight.
- Rebalance: `contrib` water-fills new money into the sleeves furthest below target (never sells); `full` also sells
  above target (to lot, all when the target is 0). Lots from `optimiser.lot_size` (B3 100 or 1 fractional, US 1,
  crypto 0.0001). Class-only sleeves get an amount (`CLASS_BUY` / `CLASS_SELL`), not tickers. Sells at an estimated
  gain over the average price get an IR flag only (no exemption, day trade or loss carry-forward). Read-only.
- Not built: F1 (`TD:` / `CDI:` instruments), F4 (`propose_allocation` in ASK), F5 (backtest route).

## Decisions (user, via the rms session, 2026-12-03)

- **Q1** Sleeves are free-form, with an optional asset class per sleeve (used for suggestions and labels).
- **Q2** Several models, each optionally tied to one LEDGER account (default: all accounts).
- **Q3** Band in absolute p.p. per sleeve, default 5.
- **Q4** Rebalancear stays read-only: trade list + CSV, never writes the LEDGER.
- **Q5** F2 then F3 first; F1 later (until then Tesouro/CDB positions show "sem preço / no price").
