# Option-adjusted spread and call analysis: `oas.py`

Functions: **OAS1** (aliases AOAS, OASD) and **FIBC** (same screen, opened on the yield-to-worst table) — `functions/oas.ts`.

## Route (GET, public data, pure calculation)

| Route | Query | Result |
| --- | --- | --- |
| `/api/oas` | `market` US\|BR, `settle`, `maturity` (YYYY-MM-DD; empty = 10-year example callable at 100 from year 3, American), `freq` 1\|2\|4\|12, `coupon` % p.a., `calls` / `puts` `YYYY-MM-DD:price,…`, `style` american\|bermudan, `sigma` % (normal vol), `a` % (mean reversion), `price` (clean) **or** `oas` (bp), `steps` | `clean, dirty, accrued, oas_bp, z_spread_bp, straight_value, option_value, oad, oac, dv01, straight_duration, callable, putable, flows [{date, years, cf, df}], steps, dt, jmax, ytw [{to, date, price, years, yield, worst}], yield_to_worst, oas_by_vol [{mult, sigma, oas_bp, option_value}], price_by_oas [{oas_bp, clean, straight}], vega_10bp, style, calls, puts, example, model {name, a, sigma, sigma_hint, sigma_from}, curve, inputs, assumptions, label, source, fixture` |

## Method

- Curves: US = Treasury par curve (`curves.h_curve`) bootstrapped to zeros (`ratesmath.bootstrap_par`), ACT/365.25;
  BR = DI1 (`coc._br_curve`, B3 swap PRE fallback), DU/252 on the ANBIMA calendar. Beyond the last node the zero rate is
  held flat.
- Hull-White one-factor trinomial tree (Hull-White 1994) fitted to the discount factors by forward induction; 24
  steps a year, at most 360. OAS is a constant added to the short rate (continuous compounding).
- Exercise: issuer call = min(continuation, call price + accrued) at each exercise date (Bermudan) or at every step
  on and after the first date (American, the last scheduled price applies); holder put = max(…).
- OAS solved by secant with a bisection fallback; Z-spread = constant add-on to the zero rates that reprices the
  straight flows. OAD / OAC = ±25 bp parallel curve shift at a fixed OAS; DV01 per 100 face.
- σ default: 1-year realized normal vol of the 2-year yield (US: FRED DGS2 via `fwcm`; BR: Tesouro Transparente LTN
  near 2 years); otherwise 1% (US) / 1.5% (BR).
- YTW: yield to each call date at its call price and to maturity (BR: compounding (1+y)^(DU/252); US: semiannual).

## Limits

No free swaption surface (σ is a realized-vol proxy), no make-whole, notice period or sinking fund, no credit curve
per issuer: the OAS is over the government / DI curve. Values are model values, labelled as such in the screen.
