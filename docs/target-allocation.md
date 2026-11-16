# ALOC — target allocation / model portfolio (scope, 2026-11-16)

Status: **scope only, nothing built, not claimed in BACKLOG.md.** Written after the user asked whether ASK can build a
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
  - `band_pct` = tolerance before a sleeve is flagged (default 5 p.p. absolute, or relative — open question Q3).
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
| `POST /api/alloc` / `PUT` / `DELETE` | save, edit, delete (UI only; never reachable from ASK) |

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
- **Rebalancear** tab: cash to invest → trade list (ticker, qty, R$), copy/export CSV. *No* auto-write to LEDGER in v1
  (open question Q4).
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

## Open questions for the user

- **Q1** Sleeves free-form (your own names) or a fixed class list (Ações BR, Ações EUA, RF pós, RF IPCA+, RF pré,
  Dólar, Cripto, Caixa)? Proposal: free-form with an optional class per sleeve for defaults.
- **Q2** One model or several (e.g. "Aposentadoria" vs "Oportunidades") each tied to a LEDGER account?
- **Q3** Band: absolute p.p. (5 p.p.) or relative (±20% of target)?
- **Q4** Should "Rebalancear" be able to write the trades into the LEDGER after a confirmation, or stay read-only?
- **Q5** Order: start with F1 (pricing Tesouro/CDB in the LEDGER) or F2 (model + drift with class-only tagging)?
