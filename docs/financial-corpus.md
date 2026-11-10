# Financial corpus (C10)

Closed cases with expected results derived **independently of the product code**, run as unit tests. Plan task C10
(`auditoria-2026-11-09/AUDITORIA_E_PLANO.md`, section 6).

- Data: `sidecar/tests/corpus/*.json`, one file per area: 55 cases in 8 files.
- Helpers: `sidecar/tests/corpus/__init__.py` (`load`, `check`, `check_all`): every corpus comparison goes through
  `check`, which applies the tolerance written in the case.
- Tests: `sidecar/tests/test_corpus_*.py` (offline; every source mocked; `_isolation` imported first).
- Run: `python -m unittest discover -s sidecar/tests -t sidecar/tests -p "test_corpus_*.py"` with `PYTHONPATH=sidecar/src`.

## Rules for a case

Every case in a corpus file carries:

| Field | Meaning |
|---|---|
| `id` | Unique across all files (`CA-`, `CAL-`, `OPT-`, `RT-`, `VAR-`, `TWR-`/`MWR-`, `FX-`/`RB-`, `PIT-`). |
| `class` | `synthetic` (built for the test, value by hand or closed form), `official` (validated against an official publication: a law, an exchange calendar, a contract specification; all three current `official` cases were recalled offline and cross-checked against an independent implementation of their rule, none against a live official feed — BACKLOG, C10 open half) or `published_reference` (a textbook or vendor documentation value). |
| `source`, `source_date` | Required unless `synthetic`: where the value comes from and when it was published or consulted. |
| `target` | The product entry point under test. |
| `inputs`, `expected` | The case. Some grids (options, the VaR portfolio) give the formula; the test evaluates it with its own implementation. |
| `derivation` | How the expected value was obtained, step by step. |
| `tolerance`, `tolerance_reason` | `abs`, `rel` and `abs_scaled` (both × max(1, abs(expected))), `exact`, or `per_metric` with a `tolerances` map; and why that size. |
| `product_convention` | Optional: a behaviour the case pins as the product's convention, not as the only correct answer. |
| `history` | Optional: a product bug the case found and that has since been fixed. |

How expected values are obtained:

- **Never** by calling the function under test. A hand calculation, a closed form evaluated in the test, or a small
  reference implementation written in the test file from the textbook formula (the options grid uses
  `statistics.NormalDist`, not the product's `erfc` helpers; the DU counts use a weekday loop over the holiday lists
  typed in `calendars.json`, not `calendar_br`).
- No new dependency (no numpy/scipy oracle).
- No network. Official and published values were **recalled offline** and each one is cross-checked in the test
  against an independent implementation of its rule or formula; `source_date` says which edition/schedule. When a
  value cannot be cross-checked that way it is not used.

`test_corpus_meta.py` fails when a case misses a field, an id repeats, a non-synthetic case has no source, a case id
is not looked up in code (`CASES["ID"]`; a comment does not count), or a case is never passed to `check`/`check_all`
(read from the AST, following variables bound to `CASES["ID"]`), so the tolerance a test applies is the one its JSON
declares. Literal tolerances left in the tests are auxiliary checks of the hand values themselves, not corpus
comparisons.

## Coverage

| Area | Cases | Entry points | Class |
|---|---|---|---|
| Splits, bonus, grupamento | CA-01, CA-02, CA-03, CA-05, CA-07, CA-08 | `totalreturn.to_current_units`, `sources.brapi.restate_dividends`, `quantdata.restate_divs`, `totalreturn.chain`, `totalreturn.dy_12m`, `ledger.positions` | synthetic |
| Dividends and JCP (gross) | CA-04, CA-06, CA-08 | `totalreturn.chain`, `totalreturn.record`/`_brazil` → `analyse`, `ledger.positions` | synthetic |
| BR calendar, DU | CAL-EASTER, CAL-BR-HOLIDAYS, CAL-BR-DU, CAL-B3-SESSIONS | `calendar_br.*`, `futures.du`, `futures.is_trading_day`, `options.year_fraction` | published / official / synthetic |
| US calendar | CAL-NYSE-HOLIDAYS (2020, 2021, 2022, 2024, 2026, 2027), CAL-VX-EXPIRY (normal branch: 2024-01, 2021-05, 2020-05; holiday branch: 2022-03, 2025-03 Good Friday, 2026-05, 2027-05 Juneteenth) | `markethours.nyse_holidays`, `sources.cboe.vx_expiry` | official |
| Crypto calendar | CAL-CRYPTO-ANNUALISATION | `totalreturn.analyse` (365 vs 252) | synthetic |
| FX conversion | FX-CROSS, FX-TO-BRL | `fx.cross`, `quantdata.to_brl` + `carry` | synthetic |
| TWR with flows, MWR | TWR-CHAIN, TWR-FLOWS-ONLY, TWR-BOOK-CARTEIRA, TWR-BOOK-CONTA, TWR-SPLIT-RESTATE, TWR-HPERF-E2E, MWR-XIRR, MWR-EXCEL-XIRR | `performance.chain`, `performance.book`, `performance.h_perf`, `ledger.xirr` | synthetic / published |
| DU/252 and CDI | RT-DI1-PU, RT-FORWARD, RT-LTN, RT-CDI-CONSTANT, RT-CDI-TIMING | `futures.pu_from_rate`/`rate_from_pu`/`dv01`/`forward_rate`/`interp_flat_forward`, `bonds.price`, `quantdata.cdi_index`, `performance.h_perf` | synthetic |
| Options | OPT-HAUG-BS, OPT-HAUG-MERTON, OPT-HULL-PRICE, OPT-HULL-GREEKS, OPT-GRID, OPT-PARITY, OPT-IV-ROUNDTRIP, OPT-IV-REFUSALS, OPT-DU-TIME | `options.bs_price`, `options.greeks`, `options.implied_vol`, `options.cont_rate` | published / synthetic |
| VaR / ES | VAR-HIST-LADDER, VAR-HIST-FRACTIONAL-K, VAR-PARAM, VAR-PORTFOLIO | `risk.tail_k`, `risk.hist_var_es`, `risk.param_var_es`, `risk.analyse` | synthetic / published |
| Rebalancing | RB-TRADE-INITIAL, RB-TRADE-REBALANCE, RB-SIMULATE-EW, RB-SCHEDULE | `backtest.trade`, `backtest.simulate`, `backtest.schedule` | synthetic |
| Point in time | PIT-TR-CHAIN, PIT-TR-ANALYSE, PIT-TR-LATER-SPLIT, PIT-CDI, PIT-TWR-BOOK, PIT-BTST-ENGINE, PIT-DCF-ASOF, PIT-BETA-ASOF | `totalreturn`, `quantdata.cdi_index`, `performance.book`, `backtest.optimised_weights`/`screen_weights`/`simulate`, `dcf.calc(asof)`, `wacc.beta_asof` | synthetic |

Point-in-time cases also guard against being vacuous: PIT-TR-LATER-SPLIT feeds raw COTAHIST bars and a brapi
DESDOBRAMENTO event and asserts that the product itself restated the past (÷ 2) before comparing; PIT-TWR-BOOK,
PIT-BTST-ENGINE (optimised weights) and PIT-DCF-ASOF assert that a change dated *before* d / R / asof does move the
result.

## Conventions the corpus pins

- **Share events:** factor = new shares per old share; the event date is the last cum date; a bar or a proceed dated on
  or before it is pre-event (÷ factor). Only DESDOBRAMENTO, GRUPAMENTO and BONIFICAÇÃO are share events.
- **Proceeds:** reinvested at the close of the ex date (the session after the last cum date). **JCP is gross** (before
  the 15% IRRF) in TRA, TR series and DVDCAL, as `totalreturn.py`, `fields.py` (DIV) and the contracts metadata say.
  The ledger stores the amount the user types and applies no withholding.
- **DU:** business days in `[start, end)`; Carnaval, Good Friday and Corpus Christi are non-business days; Nov 20 from
  2024. B3 has no session on Dec 24 and on the year's last business day, which still count as DU.
- **CDI:** the SGS 12 rate of a business day accrues into the next day, so a revision of day d's rate never moves the
  index on d. *Product convention* (RT-CDI-TIMING): on a calendar that also has non-Brazilian dates, Friday's rate shows
  on the next date of that calendar, e.g. Carnaval Monday.
- **DI1 DV01:** *product convention* (RT-DI1-PU): the analytic derivative PU × (DU/252)/(1+i) × 1e-4, not a 1 bp
  bump-and-reprice (they differ by convexity, ~0.01% at 1 year).
- **LTN PU:** truncated to 6 decimals (STN T-6), not rounded: RT-LTN's 1-year case gives 892.857142 where rounding
  would give 892.857143.
- **TWR:** external flows at the start of the day; dividends/JCP are return, deposits/withdrawals (conta) or new buys
  (carteira) are not. **MWR:** XIRR, Actual/365, like Excel.
- **VaR/ES:** positive loss fractions; historical k = ⌈n(1−c)⌉ with a guard against float noise (100 × 0.05 must be 5);
  parametric zero-mean normal; √h scaling.
- **Rebalancing:** turnover = ½ Σ|Δw| including cash (the initial purchase from cash is 1.0 and is excluded from the
  metrics); costs are bps × traded notional, paid out of the portfolio (fixed point).

## Tolerances

Per metric, in each case's `tolerance_reason`. In short: exact for dates, counts and invariance (same float operations
in the same order); 1e-12 absolute/relative for a few float operations; 1e-10 relative for sums of ~100 products
(VaR portfolio); 1e-9 × max(1, |value|) for BSM prices/greeks against the reference (two N() implementations);
1e-6 on implied volatility (the solver stops at 1e-8 in price; vega ≥ 0.01 kept); half a unit of the last published
digit for published values (Haug 5e-5, Hull 0.005 on prices); 1e-9 on the LTN PU against the expected value truncated
the same way (one unit of the 6th decimal, truncation vs rounding, fails it; checked by mutating `bonds.trunc` in a
scratch copy to no truncation and to `round`); 1e-6 on CA-06 because `totalreturn.analyse` rounds its series to 6
decimals; 1e-8 on the Excel XIRR example (Excel's own iteration tolerance).

## Product bugs found by the corpus

None open.

| Id | Finding | Status | Test |
|---|---|---|---|
| C10-B1 | `markethours.nyse_holidays` treated Juneteenth as an NYSE holiday in every year (NYSE first closed for it on 2022-06-20), so 2021-06-18, 2020-06-19 and 2015-06-19 came out as holidays, `sources.cboe.vx_expiry` gave Tuesdays for the May 2021/2020/2015 VX contracts, and `optstrat.us_sessions` undercounted those days. | Fixed 2026-11-10 (Juneteenth added from 2022 only). | `test_corpus_calendars.NyseCalendarTest` (regression) |

A newly found gap is recorded here and its test marked `expectedFailure` with a reason naming the bug; when the fix
lands the decorator is removed (an unexpected success fails the suite).

## Not covered (and why)

- **Official data series** (a published B3 factor, a BCB CDI point, PTAX fixings, ANBIMA's yearly DU totals): no
  network in this task; the STN worked examples for bonds are already validated in `test_tesouro.py`.
- **São Paulo local holidays and B3's historical closures before 2022** (25 Jan, 9 Jul, 20 Nov in São Paulo):
  `futures.is_trading_day` does not model them; whether B3 traded on each of those days cannot be checked offline.
- **NYSE special closures** (national days of mourning) and early closes: not modelled by `markethours`, documented there.
- **Taxes:** no IRRF/IR is modelled anywhere (documented in BTST/RBT/PLAN); the corpus only pins "gross".
- **Bonus shares cost basis:** the ledger handles a bonificação as a `SPLIT` with ratio 1.1, so the total cost is
  unchanged; Brazilian tax rules give bonus shares the capitalised value per share as cost. Out of scope (no tax module).
