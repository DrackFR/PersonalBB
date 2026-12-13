# Bond carry, roll, scenarios, spreads and hedge: `coc.py`, `ratesmath.py`

Functions: **COC** (aliases DURA, CVXA), **HZ1**, **ASW**, **PDH1** (aliases FIHG, FIGH), **YLDH** (alias GY) — one screen
with tabs. PXAM, TED, BLRV, FIRV, SS and MSM have their own functions since 2026-12 (`docs/pxam.md`, `docs/bondrv.md`).

## Routes (GET, public data)

| Route | Query | Result |
| --- | --- | --- |
| `/api/coc` | `market` BR\|US, `months` 1\|3\|6\|12 | `date, horizon_months, horizon_du (BR), financing {rate, label}, curve {source, date}, scenarios [{id, parallel_bp, twist}]`, `rows`: `symbol, name, kind, maturity / years, du, rate, face, unit, price, modified, macaulay, convexity, dv01, carry, roll, carry_roll, carry_bp, roll_bp, total_pct, y_roll, scenarios {id: %}, z_spread_bp, i_spread_bp, asw_bp`, BR nominal also `di_at_maturity, hedge {contract, du, di_rate, dv01_contract, contracts_per_1000}`, US `hedge {vs: "UST10Y", ratio}` |
| `/api/coc/history` | `market=BR&symbol=<Tesouro Transparente slug>` or `market=US&tenor=<years>`, `years` 1–20 | `symbol, name, maturity, points [{date, value}]`, `source` |

## Method

- BR: latest LTN / NTN-F / NTN-B / NTN-B-P buy rates (Tesouro Transparente); flows and DU from `bonds`; curve = DI1
  (`curves.br_curve`), fallback B3 swap PRE. Financing = DI implied to the horizon, fin = 1/DF(h); coupons inside the
  horizon reinvested at fin^(1/h) − 1. NTN-B: risk only (no real curve with reliable short nodes for carry).
- US: par bonds 1–30Y from the Treasury par curve; financing = last SOFR, simple ACT/360.
- Risk: ±1 bp bump of the bond's own yield (modified, Macaulay, convexity, DV01 per face).
- Horizon (`ratesmath.horizon`): carry = value at the horizon at the unchanged yield + reinvested coupons − price ×
  financing factor; roll = repricing at y_roll = y + (curve(T − h) − curve(T)) (unchanged curve); scenarios add a
  parallel shock or a ±25 bp twist (∓ up to 2Y, ± from 10Y, linear between) to y_roll. `carry_bp` = carry / DV01.
- Spreads: I-spread = y − zero(T); Z-spread = constant add-on to the curve's zero rates that reprices the bond
  (bisection); par-par ASW = (PV at the curve − price)/(face · annuity of the annual floating leg).
- Hedge: DI1 PU = 100 000/(1 + r)^(DU/252), DV01 = PU·(DU/252)/(1 + r)·1e-4; contracts per 1 000 bonds = 1 000 ·
  DV01_bond / DV01_DI1 at the DI1 vertex nearest the maturity. US: DV01 ratio vs the 10Y par bond.

## Limits

US analytics are on synthetic par bonds (FedInvest per-CUSIP prices refuse automated clients), so US spreads to the
same curve are ~0. No repo / GC rates per bond (special financing), no OAS (no free option-adjusted models for these
bullets — they have no options), no per-bond history of spreads.
