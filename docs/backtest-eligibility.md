# BTST — asset eligibility at a rebalance

Specification of when an asset can receive weight in the portfolio back-test (`BTST`,
`sidecar/src/personalbb_worker/backtest.py`). It restates the engine's documented intent (module docstring:
"An asset enters only once it has a price (and, for optimised methods, 80% of the lookback)"; HELP: "recomputed at
every rebalance … with the LB window … ending on the previous session — no look-ahead") as testable rules. Tests:
`sidecar/tests/test_backtest_eligibility.py` and `HandlerTest` in `sidecar/tests/test_backtest.py`.

## Terms

- **Session**: a date on which the asset has its own close (total-return index). The back-test calendar is the union
  of the assets' sessions; a missing close is carried forward on that calendar, but a carried-forward value is **not**
  a session of the asset.
- **Rebalance day R**: the start of the period, then the last calendar session of every month (M), quarter (Q) or
  year (A); never the final session alone. Weights change only on rebalance days.
- **Lookback L** (calendar days): `6M` = 182, `1Y` = 365 (default), `2Y` = 730, `3Y` = 1095.
- **Window W(R)** = calendar dates `[R − L, R)`: the start date is included, R itself is excluded.
- **Period start** = `today − round(365.25 × years)`; `today` is the worker's clock (tests pin it).

## Rules

1. **Price (every method).** An asset is a candidate on R only if it has a close dated on or before R. For the fixed
   methods (EW, USER, CURRENT) that is the only condition, so a listing whose first close is R itself is bought at that
   close; one whose first close is the session after R waits for the next rebalance.
2. **Minimum observations (MINVAR, MAXSHARPE, RP).** The asset also needs
   `N(L) = floor(0.8 × L × 252 / 365)` sessions inside W(R): **100** (6M), **201** (1Y), **403** (2Y), **604** (3Y).
   - The count is of the asset's **sessions**, not of calendar days: 80% of the lookback converted to trading days at
     252 sessions per 365 calendar days. A sparsely traded or suspended asset can fail it even when listed long ago.
   - The window bounds are **calendar** dates: a close dated exactly `R − L` counts; an older one does not.
   - R's own close never counts (estimation uses data up to the previous session; the trade happens at R's close).
   - On a B3 calendar (≈ 248–252 sessions a year) 201 sessions span about 290–296 calendar days; on a weekdays-only
     synthetic calendar (≈ 261 a year) they span 280. Tests therefore assert sessions, not calendar days.
3. **When eligibility is checked.** Only on rebalance days. An asset enters at the **first scheduled rebalance on which
   it meets rules 1–2**, never between rebalances. For a listing inside the window this is the first rebalance strictly
   after its N-th session (if the N-th session is R itself, it is not eligible on R).
4. **Late listing (IPO after the start).** Until it qualifies its weight is zero and the method runs on the eligible
   assets only (fixed weights renormalised; the optimiser on the eligible set). One eligible asset → 100% in it. Fewer
   than 60 common daily returns among the eligible assets → equal weights with a note. No eligible asset on a
   rebalance → no target; leading rebalances without a target are dropped, so the back-test starts at the first
   rebalance that can invest. The response notes the assets that started after the back-test.
5. **Screens (DY, MOM, VALUE, EP)** use their own rule, unchanged here: the last close strictly before R is at most 10
   calendar days old and the first close is at least 365 calendar days before R (a calendar-span check, not a session
   count); the score uses data dated before R.

6. **Flat assets (MINVAR, MAXSHARPE, RP).** An eligible asset whose **sample** variance of its returns in W(R) —
   computed before any Ledoit–Wolf shrinkage, which would make a constant price look positive — is zero, non-finite or
   below `FLAT_VAR = 10⁻⁴` × the median sample variance of the eligible set (volatility under 1% of the median
   volatility) is treated as a stale or suspended price and left out of that rebalance's optimisation; the row lists it
   in `dropped` and the notes count it. Threshold: a stock with a single ±0.1% print in a year has a variance ratio of
   about 10⁻⁵ and is caught; a genuinely low-volatility stock (vol 1/10 of the median, ratio 10⁻²) is kept. A cash-like
   ETF (vol ≈ 0.2% vs ≈ 30% for stocks, ratio ≈ 4 × 10⁻⁵) is also left out: in an equity back-test the CDI is the
   benchmark, not a holding, and keeping it would turn MINVAR/RP into "hold cash".
7. **Optimiser fallback.** When the optimiser has no answer on R the target is **equal weight** of the (non-flat)
   eligible set: every asset flat; MAXSHARPE with no attainable return above the CDI of W(R) (the highest return
   reachable within the weight bounds ≤ rf, so every Sharpe is ≤ 0 and "maximum Sharpe" would reward volatility —
   undefined); or the solver raising `ArithmeticError` (non-convergence; its subclasses such as `ZeroDivisionError`
   are bugs and propagate). RP counts as not converged when, after its coordinate sweeps stop, some Euler risk share
   w_i(Σw)_i / w'Σw is more than `RP_ACCEPT = 10⁻⁹` from its budget (or the iterate is non-finite) — not merely when
   the iteration cap is hit. CIX's RP/MINVAR baskets use the same fallback and note; PORTOPT and ERA, which show a
   portfolio rather than hold one, leave RP out with the reason (`rp_error` / `RP.error` and a note). The row carries `fallback` = reason, the notes count the reasons, `metrics.fallback_share`
   is the share of the back-test's rebalances that fell back, and above 25% a bias line says the result mixes the
   method with EW. The comparison uses the same units as PORTOPT: the assets' mean simple return per common observation
   in W(R) × 252 against the mean CDI rate per BCB business day in W(R) × 252.
   - *Why equal weight and not min-variance* (min-variance would be a fair choice for MAXSHARPE's no-excess case): EW
     is one rule for every failure and every method; it needs no second solve, so it cannot fail in turn (a
     non-convergence would fail min-variance just the same); and it is the naive-diversification baseline, so a
     fallback period dilutes the method toward a known reference instead of switching to another optimised strategy.
     Keeping the previous weights (path-dependent, undefined at the first rebalance, hides the failure) and holding
     the CDI (market timing the strategy never asked for; the simulator holds no cash asset) were rejected.

## No look-ahead (invariant)

For every method, changing or adding any close, proceeds, CDI rate or listing dated **after** R cannot change the
target weights of any rebalance on or before R, nor the portfolio values up to R. Changing the close **on** R cannot
change R's target weights (it only changes the value traded at that close). Appending later sessions to the data does
not change earlier decisions.

## Decision on the 2026-11-09 audit failure (A04 / C04)

`HandlerTest.test_late_listing_enters_later_and_minvar` asserted that a late listing enters more than **290 calendar
days** after its first close, with the period dated from the real `date.today()`. Under rules 2–3 the engine enters at
the first month end strictly after the 201st session; on the test's weekday calendar that is 281–313 calendar days
after the listing depending on where the month ends fall, so the assertion passed or failed with the day the suite
ran (a 62-day clock sweep: 42 pass, 20 fail; on 2026-11-09 the 201st session is 2026-03-24 and the entry is
2026-03-31, 287 days). The engine follows its documented rule; **the test was wrong**. It now pins the clock and
asserts the exact entry rebalance (first month end after the 201st session) and that at least 201 sessions precede it.
