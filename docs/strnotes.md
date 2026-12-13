# Structured notes: `strnotes.py`

Function: **SND** (alias YASN) — `functions/strnotes.ts`.

## Route (GET, pure calculation)

| Route | Query | Result |
| --- | --- | --- |
| `/api/strnotes` | `structure` PPN\|RC\|DIGITAL\|AUTOCALL, `market` BR\|US (curve), `ticker` (realized vol), `vol` %, `years`, `strike` %, `participation` %, `protection` %, `cap` %, `coupon` % p.a., `ki` %, `autocall` %, `coupon_barrier` %, `freq` 1\|2\|4\|12, `memory` 0\|1, `q` dividend %, `credit_bp`, `fee` % | `value, floor, option, delta_1pct, vega_1pt, issue_price, margin, rate, payoff [{ratio, payoff}]`, PPN `fair_participation, option_unit`, DIGITAL `probability`, AUTOCALL `stderr, call_prob, expected_life, dates`; `structure, market, ticker, params, vol, vol_from, realized {vol, source, from, to, spot, n}, curve, paths, label, assumptions, source, fixture` |

## Method

- Discounting: the market's zero curve (`oas.curve_for`: DI1 or Treasury) plus the credit spread.
- PPN = protection × DF + participation × call spread (Black-Scholes, optional cap); fair participation zeroes the
  margin. RC = bond (100 + coupons) − put (European, or knock-in put by Monte Carlo). DIGITAL = protection + coupon ×
  N(d2). AUTOCALL = Monte Carlo GBM, 20 000 antithetic paths, fixed seed (common random numbers for the delta / vega
  bumps), coupon barrier with optional memory, knock-in at maturity.
- Realized vol: 1-year daily log returns of the ticker (`stats_api.closes`), else 25%.
- Margin = issue price (100 − fee) − theoretical value.

## Limits

Flat volatility (no smile or skew surface is free), no correlation products, no issuer-specific credit curve.
