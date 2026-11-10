# DCF Monte Carlo (DCFMC, W5-1)

`GET /api/dcfmc/<ticker>` (`sidecar/src/personalbb_worker/dcfmc.py`) · terminal function `DCFMC <TICKER>` (alias `MCDCF`).

The distribution of the DCF per-share value when growth, EBIT margin, investment, the discount rate and the terminal
growth are uncertain, plus a tornado of which one moves the value most. It is **not a forecast and not a confidence
interval**: it is the dispersion of the DCF value under the stated uncertainties.

## How it works

- The base case is exactly what `/api/dcf/<t>/calc` returns for the same query (every DCF assumption query parameter —
  `wacc`, `g`, `years`, `tv`, `exit`, `scenario`, `asof`, `mode`, `hist`, driver overrides… — is passed through to
  `dcf.calc`), computed once. The module only reads it (drivers_used, valuation, history, settings); it never reads
  saved cases, never writes, never fetches.
- Each draw recomputes the value with the engine's own pure pieces (`dcf.project`, `dcf.fcff_value`, `dcf.bridge`), not
  `dcf.evaluate`, so 2000 draws take about 0.03–0.1 s after the DCF itself (WEGE3: DCF 19 s cold, MC 0.03 s).
- Guard: the unperturbed reconstruction must reproduce the engine's per-share value to 1e-9 (relative), else no
  distribution is returned. Tests check the same with the scenarios, exit multiple, mid-year off and a stub year.

## Drivers

| key | perturbation | σ |
|---|---|---|
| `growth` | additive shift (pp) to every explicit year, Normal | std of the annual growth history (≥ 4 points), else 3 pp |
| `margin` | additive shift (pp) to every explicit year, Normal | std of the annual EBIT margin (≥ 4), else 2 pp |
| `capex` | capex % of revenue × factor, factor = exp(N(0, s)) (lognormal, median 1) | std of ln(capex % of revenue) (≥ 4 positive points), else 0.25 |
| `wacc` | additive shift (pp), Normal | 1 pp (default) |
| `g` | additive shift (pp) in the terminal value only, Normal | 0.5 pp (default); not drawn with `tv=exit` |

Why capex is multiplicative: it is positive and its relative error is what scales; a multiplicative error never makes
it negative. D&A, working capital, tax and the exit multiple stay at the base path. The default growth path fades towards
g; the Monte Carlo moves g in the terminal value only and keeps the explicit growth path fixed.

Draws are **independent** across drivers (no correlation). Query overrides: `sd_growth`, `sd_margin`, `sd_capex`,
`sd_wacc`, `sd_g`; `n` (default 2000, 100–20000), `seed` (default 7). Every driver is reported with its source
(`history` with `n_hist`, `default` with the reason, or `user`): a σ that cannot be estimated is never 0.

## Rejection

A draw is rejected, counted by reason and never clamped, when WACC <= 0, WACC <= g + 0.5 pp (Gordon), projected revenue
<= 0, the result is not finite, or the engine returns no value. `n`, `n_valid`, `n_rejected` and `rejections` are in the
output; fewer than 50% valid gives `reliable: false` and a warning. When more than 5% of the draws are rejected,
`rejection_warning` (pt/en, shown as a banner in the UI) says the distribution is truncated: the WACC <= g + 0.5 pp rule
discards the highest-value draws, so the high end is cut. If the base case itself has WACC - g <= 0.5 pp there is no
distribution, with that reason.

## History sigma

A history sigma above its cap (`SD_MAX`: 30 pp growth and margin, 2 log capex) is capped and reported as
`history_clamped` with `raw_sd` and a warning. Outlier years are not excluded.

## Missing data

- Base flagged `pit.coverage == "incomplete"`, or no per-share value (no shares/WACC, errors): `available: false`,
  `value: null`, `reasons` = the DCF's own warnings, errors and missing inputs (`incomplete: true` for the coverage
  case). Never a zero.
- Value exists but no price: the distribution is returned, `prob_above_price` and `upside_percentiles` are null, and a
  warning says "Sem preço" / "No price".
- Banks and insurers (model RIM): `available: false, unsupported: true` and an explicit message; no number.
- Minorities / non-operating assets that the DCF assumed 0 (`assumed_zero`): a warning repeats it.

## Assumptions from the DCF screen

The DCF screen's DCFMC button calls `setDcfContext(ticker, a)` (exported by `dcfmc.ts`) with the same `a=` JSON it sends
to `/api/dcf/<t>/calc`; DCFMC then sends it to `/api/dcfmc` (chip "premissas do DCF", click to reset to the defaults).
Opened by typing `DCFMC <T>`, it uses the default DCF assumptions and says so. Any DCF query parameter (`a`, `asof`,
`mode`, `scenario`, `wacc`…) passes through the route.

## Caveats (also in the Method tab)

Explicit growth path fixed when g is drawn; growth/margin shocks are persistent level shifts fully correlated across years
and the year-to-year sigma is used as the level sigma (overstates cumulative dispersion); lognormal capex has median 1 but
mean exp(s^2/2); the rejection rule truncates the high end.

## Output (available)

`base` (per_share, price, upside, wacc, g, tv…), `stats` (mean, sd, min, max, share_nonpositive), `percentiles`
(p5 p10 p25 p50 p75 p90 p95), `histogram` (40 bins with fixed edges from P1 to P99, under/over counts),
`prob_above_price`, `upside_percentiles` (% vs price), `tornado` (per driver: the value with it at its own P10 and P90,
others at base, `swing`, sorted by swing; a row with one rejected end has `one_end_rejected`, `swing_partial` and is sorted by that side), `drivers`, `rejections`, `method` (pt/en), `warnings`.

The tornado shows sensitivity to the *stated size of each uncertainty*; changing a σ changes its bar.
