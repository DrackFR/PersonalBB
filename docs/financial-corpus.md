# Financial corpus (C10)

Closed cases with expected results derived **independently of the product code**, run as unit tests. Plan task C10
(`auditoria-2026-11-09/AUDITORIA_E_PLANO.md`, section 6).

- Data: `sidecar/tests/corpus/*.json`, one file per area plus `official.json`: 87 cases in 9 files.
- Official answers: `sidecar/tests/corpus/fixtures/*.json`, what was fetched from the official publishers on
  2026-11-10 and 2026-11-11, each file with its publisher, exact URL and retrieval date (22 files).
- Helpers: `sidecar/tests/corpus/__init__.py` (`load`, `fixture`, `check`, `check_all`): every corpus comparison goes
  through `check`, which applies the tolerance written in the case.
- Tests: `sidecar/tests/test_corpus_*.py` (offline; every source mocked; `_isolation` imported first).
- Run: `python -m unittest discover -s sidecar/tests -t sidecar/tests -p "test_corpus_*.py"` with `PYTHONPATH=sidecar/src`
  (106 tests, no expected failure left: C10-B4 and C10-B5 below were fixed on 2026-11-11; C10-B2 and C10-B3 are fixed for the dates and events B3's
  records confirm).

## Rules for a case

Every case in a corpus file carries:

| Field | Meaning |
|---|---|
| `id` | Unique across all files (`CA-`, `CAL-`, `OPT-`, `RT-`, `VAR-`, `TWR-`/`MWR-`, `FX-`/`RB-`, `PIT-`, `OFF-`). |
| `class` | `synthetic` (built for the test, value by hand or closed form), `official` (an official publication: a law, an exchange calendar, a contract specification, a central-bank series) or `published_reference` (a textbook or vendor documentation value). `official` alone does not say the value was fetched: see `retrieved`. |
| `source`, `source_date` | Required unless `synthetic`: where the value comes from and when it was published or consulted. A value typed from memory says "recalled offline". |
| `retrieved`, `fixtures` | Only on a case whose value was **fetched live**: the day, and the files of `corpus/fixtures/` that hold the fetched answer. `source` then carries the exact URL and `source_date` says "live official source, retrieved …" (or names the archive copy). 33 cases have them (list below). |
| `target` | The product entry point under test. |
| `inputs`, `expected` | The case. Some grids (options, the VaR portfolio) give the formula; the test evaluates it with its own implementation. |
| `derivation` | How the expected value was obtained, step by step. |
| `tolerance`, `tolerance_reason` | `abs`, `rel` and `abs_scaled` (both × max(1, abs(expected))), `exact`, or `per_metric` with a `tolerances` map; and why that size. |
| `product` | On the cases of `official.json`: what the product computed from the same official inputs on the day of the check, and whether it matched. A dated record, never an expectation. |
| `product_convention` | Optional: a behaviour the case pins as the product's convention, not as the only correct answer. |
| `history` / `finding` | Optional: a product bug the case found: fixed (`history`) or still open (`finding`, with an `expectedFailure` test). |

How expected values are obtained:

- **Never** by calling the function under test. A hand calculation, a closed form evaluated in the test, a small
  reference implementation written in the test file, or a value published by an official source and stored in a
  fixture.
- A reference implementation must not share the product's formula when a different route exists: the options grid is
  priced three ways (the product; the textbook closed form with `statistics.NormalDist`; and the discounted expected
  payoff by Simpson quadrature, with no closed form and no N()), and the greeks are also checked as numerical
  derivatives of the quadrature price. The DU counts use a weekday loop over the holiday lists typed in
  `calendars.json`, which are in turn asserted equal to ANBIMA's fetched list. The LTN PU is re-derived in 50-digit
  decimal arithmetic and truncated by integer floor, not with the product's `Decimal.quantize`.
- No new dependency (no numpy/scipy oracle).
- **No network at test time.** Official values were fetched once, on 2026-11-10, and stored in `corpus/fixtures/`
  with their provenance. Where the product has a parser for the source (BCB SGS, BCB Olinda PTAX, brapi), the test
  hands it the stored answer through a stand-in for the HTTP call, so the parsing is part of what is compared.
- Values that were not fetched stay "recalled offline" and are cross-checked in the test against an independent
  implementation of their rule or formula; they are listed under "Still open".

`test_corpus_meta.py` fails when a case misses a field, an id repeats, a non-synthetic case has no source, a case id
is not looked up in code (`CASES["ID"]`; a comment does not count), a case is never passed to `check`/`check_all`
(read from the AST, following variables bound to `CASES["ID"]`), so the tolerance a test applies is the one its JSON
declares, or **a case claims a live source without a stored answer** (`retrieved` ⇔ `source_date` says so; each
named fixture exists, carries the same retrieval date, a publisher and a URL; every fixture belongs to a case; every
case of `official.json` records what the product computed). Literal tolerances left in the tests are auxiliary checks
of the hand values themselves, not corpus comparisons.

## Coverage

| Area | Cases | Entry points | Class |
|---|---|---|---|
| Splits, bonus, grupamento | CA-01, CA-02, CA-03, CA-05, CA-07, CA-08 | `totalreturn.to_current_units`, `sources.brapi.restate_dividends`, `quantdata.restate_divs`, `totalreturn.chain`, `totalreturn.dy_12m`, `ledger.positions` | synthetic |
| Dividends and JCP (gross) | CA-04, CA-06, CA-08 | `totalreturn.chain`, `totalreturn.record`/`_brazil` → `analyse`, `ledger.positions` | synthetic |
| BR calendar, DU | CAL-EASTER, CAL-BR-HOLIDAYS, CAL-BR-DU, CAL-B3-SESSIONS | `calendar_br.*`, `futures.du`, `futures.is_trading_day`, `options.year_fraction` | published / official (live) / synthetic |
| US calendar | CAL-NYSE-HOLIDAYS (2020, 2021, 2022, 2024, 2026, 2027), CAL-VX-EXPIRY (normal branch: 2024-01, 2021-05, 2020-05; holiday branch: 2022-03, 2025-03 Good Friday, 2026-05, 2027-05 Juneteenth) | `markethours.nyse_holidays`, `sources.cboe.vx_expiry` | official (recalled) |
| Crypto calendar | CAL-CRYPTO-ANNUALISATION | `totalreturn.analyse` (365 vs 252) | synthetic |
| FX conversion | FX-CROSS, FX-TO-BRL | `fx.cross`, `quantdata.to_brl` + `carry` | synthetic |
| TWR with flows, MWR | TWR-CHAIN, TWR-FLOWS-ONLY, TWR-BOOK-CARTEIRA, TWR-BOOK-CONTA, TWR-SPLIT-RESTATE, TWR-HPERF-E2E, MWR-XIRR, MWR-EXCEL-XIRR | `performance.chain`, `performance.book`, `performance.h_perf`, `ledger.xirr` | synthetic / published (live) |
| DU/252 and CDI | RT-DI1-PU, RT-FORWARD, RT-LTN, RT-CDI-CONSTANT, RT-CDI-TIMING | `futures.pu_from_rate`/`rate_from_pu`/`dv01`/`forward_rate`/`interp_flat_forward`, `bonds.price`, `quantdata.cdi_index`, `performance.h_perf` | synthetic |
| Options | OPT-HAUG-BS, OPT-HAUG-MERTON, OPT-HULL-PRICE, OPT-HULL-GREEKS, OPT-GRID, OPT-QUADRATURE, OPT-GREEKS-FD, OPT-PARITY, OPT-IV-ROUNDTRIP, OPT-IV-REFUSALS, OPT-DU-TIME | `options.bs_price`, `options.greeks`, `options.implied_vol`, `options.cont_rate` | published (recalled) / synthetic |
| VaR / ES | VAR-HIST-LADDER, VAR-HIST-FRACTIONAL-K, VAR-PARAM, VAR-PORTFOLIO | `risk.tail_k`, `risk.hist_var_es`, `risk.param_var_es`, `risk.analyse` | synthetic / published (recalled) |
| Rebalancing | RB-TRADE-INITIAL, RB-TRADE-REBALANCE, RB-SIMULATE-EW, RB-SCHEDULE | `backtest.trade`, `backtest.simulate`, `backtest.schedule` | synthetic |
| Point in time | PIT-TR-CHAIN, PIT-TR-ANALYSE, PIT-TR-LATER-SPLIT, PIT-CDI, PIT-TWR-BOOK, PIT-BTST-ENGINE, PIT-DCF-ASOF, PIT-BETA-ASOF | `totalreturn`, `quantdata.cdi_index`, `performance.book`, `backtest.optimised_weights`/`screen_weights`/`simulate`, `dcf.calc(asof)`, `wacc.beta_asof` | synthetic |
| Official values (live) | OFF-CDI-POINTS, OFF-CDI-ACCUM-B3, OFF-CDI-MONTH-BCB, OFF-CDI-ACCUM-B3-2015-2020, OFF-CDI-MONTH-BCB-2015-2020, OFF-CDI-ACCUM-BCB, OFF-PTAX, OFF-PTAX-YEAR-END, OFF-ANBIMA-DU, OFF-CDI-DAYS-BCB, OFF-B3-SESSIONS, OFF-B3-SP-CLOSURES, OFF-B3-SESSIONS-2010-2018, OFF-B3-SP-CLOSURES-2010-2018, OFF-B3-SESSIONS-1998-2009, OFF-B3-CLOSURES-1998-2009, OFF-B3-SESSIONS-BEFORE-1998, OFF-B3-FACTOR-MGLU3, OFF-B3-FACTORS-ITUB-PETR-VALE, OFF-B3-REAL-CLOSES, OFF-B3-REAL-CLOSES-2, OFF-B3-ITUB4-2011, OFF-B3-VALE-1997, OFF-B3-VALE-1996, OFF-B3-ITUB4-EVENT-DATES, OFF-NYSE-HOLIDAYS, OFF-NYSE-HOLIDAYS-ARCHIVE, OFF-VX-EXPIRY, OFF-VX-EXPIRY-HISTORY, OFF-NORMAL-QUANTILES | `sources.bcb` → `quantdata.cdi_rates`/`cdi_index`, `sources.bcb_olinda.ptax` → `fx.matrix`/`fx.series` → `quantdata.ptax`/`to_brl`, `calendar_br.*`, `futures.is_trading_day`/`SP_CLOSURES`/`first_business_day`, `stats_api.h_events` → `brapi.share_events` → `totalreturn.to_current_units`, `brapi.restate_dividends`, `markethours.nyse_holidays`, `sources.cboe.vx_expiry`, `risk.param_var_es` | official (live or archive copy) |

Point-in-time cases also guard against being vacuous: PIT-TR-LATER-SPLIT feeds raw COTAHIST bars and a brapi
DESDOBRAMENTO event and asserts that the product itself restated the past (÷ 2) before comparing; PIT-TWR-BOOK,
PIT-BTST-ENGINE (optimised weights **and the DY/MOM screens**) and PIT-DCF-ASOF assert that a change dated *before*
d / R / asof does move the result, by the amount a hand calculation gives where there is one (a proceed on the session
before R adds amount / close to the DY score; one dated R adds nothing).

## Official values (fetched 2026-11-10 and 2026-11-11)

Each line: what was fetched, from where, and whether the product matched. The exact URLs are in the cases and in the
fixtures.

| Case | Official value | Source (fixture) | Product |
|---|---|---|---|
| OFF-CDI-POINTS | 295 daily CDI rates, 2023-12-01 to 2025-01-31 (e.g. 0.045513% a.d. on 2023-12-13, 0.043739 on 2023-12-14, 0.041957 on 2024-02-09 and 2024-02-14, 0.045513 on 2024-12-24 and 2024-12-31, 0.049037 on 2025-01-30); annualised 12.15 / 11.65 / 11.15 / 13.15% a.a. | BCB SGS 12 and 4389, `api.bcb.gov.br` (`bcb_sgs_cdi`) | match (parser returns each published value; (1+r)^252−1 within 0.005 pp) |
| OFF-CDI-ACCUM-B3 | accumulated DI factor: 2024-01-02→2025-01-02 **1.10875983** (253 days); 2024-02-09→02-14 1.00041957; →02-15 1.00083932; 2024-11-14→11-21 1.00125924; 2024-03-01→04-01 1.00831674; 2024-12-23→2025-01-02 1.00273389 | B3 Calculadora de Renda Fixa, `calculadorarendafixa.com.br` (`b3_di_accumulated`) | match on the six (largest difference 3.96e-9, tolerance 5e-9) |
| OFF-CDI-MONTH-BCB | CDI accumulated in the month, Dec 2023 to Jan 2025: 0.89, 0.97, 0.80, 0.83, 0.89, 0.83, 0.79, 0.91, 0.87, 0.84, 0.93, 0.79, 0.93, 1.01 % | BCB SGS 4391 (`bcb_sgs_cdi`) | match on the 14 months (closest: Sep 2024, 0.835157 vs 0.84) |
| OFF-PTAX | USD closing ask 4.9804 (8 Feb 2024), 4.9717 (9 Feb), 4.9723 (14 Feb, Ash Wednesday, opening bulletin only at 14:41), 4.9710 (15 Feb); no bulletin 10–13 Feb; EUR ask 5.3604 / 5.3635 / 5.3343 / 5.3498 and parity 1.0763 / 1.0788 / 1.0728 / 1.0762 | BCB Olinda PTAX `CotacaoMoedaPeriodo` (`bcb_ptax`) | match: parser, closing selection, carry of Friday's fixing over Carnaval, EUR/USD cross within 6.0e-6 of the published parity |
| OFF-ANBIMA-DU | national holidays 2001–2050; DU per year, e.g. 2020: 251, 2021: 251, 2022: 251, 2023: 249, 2024: 253, 2025: 252, 2026: 249 | ANBIMA `feriados/fer_nacionais/<year>.asp` (`anbima_feriados_nacionais`) | match: same holiday set and same total in each of the 50 years |
| OFF-CDI-DAYS-BCB | days with a CDI rate per year 2001–2025 (6281 observations); they are exactly ANBIMA's business days | BCB SGS 12, 2001-01-02 to 2026-11-09 (`bcb_sgs_cdi`) | match in the 25 years |
| OFF-B3-SESSIONS | B3 no-trading days of 2019–2026: national holidays, 24 Dec, the year's last business day; trading on São Paulo's holidays in 2020 (9 Jul, 20 Nov) and from 2022; sessions per year 248 / 249 / 247 / 250 / 248 / 251 / 250 / 247 | B3 Calendário de negociação, live page (2021–2026) and Internet Archive copies of the same page (2019, 2020) (`b3_calendario`) | match on 2083 weekdays |
| OFF-B3-SP-CLOSURES | B3 closed on 2019-01-25, 2019-07-09, 2019-11-20, 2021-01-25, 2021-07-09 | same | match since the C10-B2 fix (`futures.SP_CLOSURES`); before it the product said session |
| OFF-B3-FACTOR-MGLU3 | MGLU: DESDOBRAMENTO 300% (last cum date 2020-10-13 → 4 per 1), GRUPAMENTO 0,1 (2024-05-24), BONIFICACAO 5% (2025-12-29 → 1.05) | B3 Empresas listadas, `GetListedSupplementCompany` (`b3_eventos_mglu`; the brapi answer of the same day is stored beside it as the product's input) | match: dates, new-per-old ratios, restated closes and proceeds |
| OFF-NYSE-HOLIDAYS | NYSE holidays 2026, 2027, 2028 (2028 has no New Year's Day holiday) | NYSE Holidays & Trading Hours (`nyse_cboe`) | match |
| OFF-VX-EXPIRY | expiry of the nine listed monthly VX contracts, Nov 2026 to Jul 2027 (May 2027: Tuesday 2027-05-18) | Cboe VX delayed quotes (`nyse_cboe`) | match |
| OFF-B3-SESSIONS-2010-2018 | B3 sessions of 2010–2018: 247 / 249 / 246 / 248 / 248 / 246 / 249 / 246 / 245 per year; the only national business days without a session are 24 Dec, the year's last business day, São Paulo's local holidays and 12 Jun 2014 (World Cup opening); 4 and 8 Jul 2014 had special hours and are sessions | B3 COTAHIST on B3's live server: yearly files 2010–2013 (read in full) and the existence of each weekday's daily file 2014–2021 (`b3_sessoes_cotahist`); cross-check: the exchange's "Calendário do Mercado" pages of 2011–2018, **Internet Archive copies** (`b3_calendario_2011_2018`) | match on 2347 weekdays after the extension of `futures.SP_CLOSURES`; the 2011–2016 calendars equal the COTAHIST result day by day, and the daily-file method reproduces B3's 2019–2021 calendars |
| OFF-B3-SP-CLOSURES-2010-2018 | 20 local closures: 25 Jan 2010, 2011, 2012, 2013, 2016, 2017, 2018; 9 Jul 2010, 2012, 2013, 2014, 2015, 2018; 20 Nov 2012, 2013, 2014, 2015, 2017, 2018; 12 Jun 2014 | same | **mismatch before** (the product said session), match after the extension; `futures.SP_CLOSURES` must equal the 25 stored dates of 2010–2021 |
| OFF-B3-FACTORS-ITUB-PETR-VALE | ITUB4: bonus 3% (2025-12-23), split 50% (2018-11-19), reverse split 0,01 (2011-10-31); PETR4: bonus 33,3333% (1994-03-25), reverse split 0,01 (2000-06-21), split 100% (2008-04-25); VALE3: reverse split 0,1 (1996-04-10), bonus 100% (1997-04-18), split 100% (2007-08-31) | B3 Empresas listadas, live (`b3_eventos_itub_petr_vale`, with the brapi answers of the same day as the product's input) | match on the eight events compared (PETR4's 4/3 within 5e-8: the provider's single precision); the ITUB4 reverse split of 2011 is compared in OFF-B3-ITUB4-2011 |
| OFF-B3-REAL-CLOSES | as-traded closes on the last cum date and the ex date of seven events: MGLU3 104.00 → 25.68 (1:4), 1.32 → 13.15 (10:1), 9.35 → 8.94 (5% bonus); ITUB4 52.72 → 34.69 (50% split), 40.26 → 39.10 (3%), 35.34 → 32.30 (10%, 2025), 35.55 → 32.83 (10%, 2013); B3's "ex" marker (EB / EG) on each ex date | B3 COTAHIST daily files of 2018–2025 and the yearly file of 2013, live (`b3_cotahist_fechamentos`) | match: the restated cum close is continuous with the ex close (0.03% to 1.6%); two of brapi's events that B3's events answer does not list (ITUB4 2013 and March 2025) are confirmed by B3's quotes |
| OFF-B3-ITUB4-2011 | ITUB4 closed at 32.73 on 2011-10-31 and at 32.13 on 2011-11-01: the "GRUPAMENTO 0,01" B3 lists with that last cum date had no net effect on the share | B3 COTAHIST yearly file of 2011, live (`b3_cotahist_fechamentos`) | **mismatch** (C10-B3, open): the product multiplies ITUB4 closes and proceeds dated on or before 2011-10-31 by 100 |
| OFF-CDI-ACCUM-B3-2015-2020 | accumulated DI factor: 2015 **1.13239158** (250 days), 2016 1.13999103 (251), both 1.29091624, 2020 1.02757816 (251), 6→13 Aug 2020 1.00037351, 30 Dec 2015→5 Jan 2016 1.00157571, 23 Dec 2020→4 Jan 2021 1.00044822 | B3 Calculadora de Renda Fixa, live (`b3_di_accumulated_2015_2020`); daily rates BCB SGS 12, 2014-12 to 2017-01 and 2019-12 to 2021-01 (`bcb_sgs_cdi_2015_2020`) | match on the seven (largest difference 4.21e-9) |
| OFF-CDI-MONTH-BCB-2015-2020 | CDI accumulated in the month, 40 months (Dec 2014–Jan 2017, Dec 2019–Jan 2021; e.g. Aug 2015 1.11, Jul 2020 0.19) | BCB SGS 4391, live (`bcb_sgs_cdi_2015_2020`) | match on the 40 (closest: Jan 2016, 1.054925 vs 1.05) |
| OFF-PTAX-YEAR-END | USD closing ask 26 Dec 2024–3 Jan 2025: 6.1656, 6.1991, 6.1923, 6.1923, 6.2086, 6.1563; 30 Dec: closing 6.1923 published with the last intermediate bulletin (6.2293); 31 Dec: opening and closing only, repeating the dollar of the 30th; closings and parities of EUR, GBP, AUD (type B) and JPY, CHF, CAD (type A) | BCB Olinda PTAX `CotacaoMoedaPeriodo` and `Moedas`, live (`bcb_ptax_2024_year_end`) | match: the closing is taken, the year-end fixing is found, the crosses reproduce the published parities by currency type |
| OFF-NYSE-HOLIDAYS-ARCHIVE | NYSE holidays 2020, 2021, 2022, 2024 (and the schedules published in advance for 2023 and 2025) | NYSE Holidays & Trading Hours, **Internet Archive copies** captured 2020-06-21, 2021-12-13, 2022-11-12, 2024-06-14 (`nyse_archive`) | match; the lists recalled in CAL-NYSE-HOLIDAYS are these tables |
| OFF-VX-EXPIRY-HISTORY | last trade date of the expired VX contracts May 2020, May 2021, Mar 2022, Jan 2024, Mar 2025, May 2026 | Cboe VX historical data files, live (`cboe_vx_history`) | match; the dates recalled in CAL-VX-EXPIRY are these |
| OFF-NORMAL-QUANTILES | z = 1.282, 1.645, 1.960, 2.326, 2.576, 3.090 (3 decimals) | NIST e-Handbook, t table, normal row, live (`nist_normal`) | match |
| OFF-B3-SESSIONS-1998-2009 | the exchange's sessions of 1998-2009: 246 / 246 / 248 / 246 / 249 / 250 / 249 / 249 / 246 / 245 / 249 / 246 per year; never a session on a national holiday; 24 Dec and the year's last business day closed every year; the other closed national business days are São Paulo's holidays (20 Nov only from 2006: a session in 2000-2003) and Holy Thursday in 1998 and 1999; 11 Sep 2001 was a session | B3 COTAHIST yearly files A1998-A2009, live, **retrieved 2026-11-11** (`b3_sessoes_cotahist_1998_2009`); before the 2008 merger these are Bovespa's cash-equity sessions; no archived calendar for these years | match on 3131 weekdays after the extension of `futures.SP_CLOSURES` |
| OFF-B3-CLOSURES-1998-2009 | 23 closures: 25 Jan 1999, 2000, 2001, 2002, 2005, 2006, 2007, 2008; 9 Jul 1998, 1999, 2001, 2002, 2003, 2004, 2007, 2008, 2009; 20 Nov 2006-2009; Holy Thursday 1998-04-09 and 1999-04-01 | same | **mismatch before** (the product said session), match after; `futures.SP_CLOSURES` must equal the 48 stored dates of 1998-2021 |
| OFF-B3-REAL-CLOSES-2 | cum close and ex-date open (per share) of ten events: PETR4 84.30 → 42.58 (split, 2008) and 0.515 → 51.60 (100:1 reverse split, 2000; quoted per thousand before); VALE3 96.98 → 48.60 (split, 2007); and seven provider-only events: ITUB4 bonuses of 2009, 2014, 2015, 2016, MGLU3 8:1 reverse split of 2015 and 1:8 splits of 2017 and 2019; B3's "ex" marker on each ex date; PETR3 and VALE5 behave the same | B3 COTAHIST yearly files of 2000, 2007, 2008, 2009 and twelve daily files of 2014-2019, live, **retrieved 2026-11-11** (`b3_cotahist_fechamentos_2`) | match: the restated cum close is continuous with the ex open (0.15% to 4.3%); the seven brapi "manual" events that B3's events answer does not list are confirmed by B3's quotes |
| OFF-B3-VALE-1997 | Vale ON 29.95 on 1997-04-18 and 29.90 on 1997-04-22, PN 26.10 and 26.00 (open): the BONIFICACAO of 100% B3 lists with that last cum date did not change the share's unit | B3 COTAHIST yearly file of 1997, live, **retrieved 2026-11-11** (`b3_cotahist_fechamentos_2`) | **mismatch before** (prices before it halved), match after the two pairs were added to `brapi.NET_ZERO_EVENTS` |
| OFF-B3-VALE-1996 | Vale PN 0.146 a share on 1996-04-10 (146.00 per thousand) and 18.25 on 1996-04-11; ON 0.215 and 26.00: 1000 shares became 8, not the 100 of the listed GRUPAMENTO 0,1 | B3 COTAHIST yearly file of 1996, live, **retrieved 2026-11-11** (`b3_cotahist_fechamentos_2`) | **mismatch** (C10-B5, open): VALE3 before the event is restated 12.5 times too small |
| OFF-B3-ITUB4-EVENT-DATES | ITAU4 (the ITUB4 line before May 2009) 92.15 on 2007-09-28 and 47.40 on 2007-10-01; 50.46 on 2008-05-30 and 38.60 on 2008-06-02: the first ex sessions are the dates brapi gives as last cum dates | B3 COTAHIST yearly files of 2007, 2008, 2009, live, **retrieved 2026-11-11** (`b3_cotahist_fechamentos_2`) | **mismatch** (C10-B4, open): the two ex sessions are restated once too often |
| OFF-B3-SESSIONS-BEFORE-1998 | the exchange's sessions of 1986-1997 (248 / 240 / 246 / 242 / 241 / 247 / 247 / 246 / 245 / 245 / 248 / 249 per year) and the 72 weekdays on which they differ from the rule `futures.is_trading_day` applies: Ash Wednesday (to 1996) and Holy Thursday closed, 25 Jan, election days, bank holidays (1 Feb 1991, 1 Jul 1994), multi-day closures of 1986-1990 and, to 1990, sessions on days the national calendar has as holidays | B3 COTAHIST yearly files A1986-A1997, live, **retrieved 2026-11-11** (`b3_sessoes_cotahist_1986_1997`); there is no file before 1986 | the product disagrees in every one of the twelve years, on exactly the stored days; `futures.SESSIONS_VALID_FROM = 1998-01-01` records the limit (no behaviour change) |
| OFF-CDI-ACCUM-BCB | BCB's "Índice de correção no período" for the thirteen stored windows (2024: 1,10875983; 2015: 1,13239158; 2016: 1,13999103; 2015-2016: 1,29091624; 2020: 1,02757816; the short ones) and for 13→14 Dec 2023 (1,00045513, the rate of the 13th) | BCB Calculadora do cidadão, "Correção de valor pelo CDI", form submitted with the user's approval, live, **retrieved 2026-11-11** (`bcb_calculadora_cdi`) | match on the fourteen (largest difference 4.21e-9); BCB's index equals B3's factor on the thirteen shared windows; same date convention in the three: start date included, end date excluded |
| CAL-BR-HOLIDAYS, CAL-B3-SESSIONS | the lists typed in `calendars.json` equal ANBIMA's and B3's fetched lists | (`anbima_feriados_nacionais`, `b3_calendario`) | match |
| MWR-EXCEL-XIRR | the five flows and 0.373362535 of Microsoft's XIRR example | Microsoft Support (`microsoft_xirr`) | match (1e-8) |

What the official values settle about the conventions below: DU is counted on `[start, end)` and the CDI rate of a
day accrues into the next (B3's factor from 9 to 14 Feb 2024 is the single rate of 9 Feb); 24 Dec and the year's last
business day accrue CDI (B3's factor from 23 Dec 2024 to 2 Jan 2025 has six rates) although B3 holds no session; the
share-event factor is new shares per old share and the event date is the last cum date (B3's as-traded closes: the cum
close divided by the factor is continuous with the next session's close, which carries B3's "ex" marker).

### Provenance, plainly

- **Live official site** (the publisher's own server, 2026-11-10): BCB SGS and Olinda; B3's listed-companies answers, COTAHIST
  files and trading calendar of 2021-2026; ANBIMA; NYSE's table of 2026-2028; Cboe's contract list and historical files;
  NIST; Microsoft. The DI factor comes from `calculadorarendafixa.com.br`, taken as B3's from its page title ("CALC Powered
  by B3"); it is not on b3.com.br.
- **Internet Archive copy of the publisher's own page** (retrieved 2026-11-10): B3 / BM&FBOVESPA calendars of 2011-2020;
  NYSE holiday tables of 2020-2025. For 2017 and 2018 the archived calendar names São Paulo's holidays but does not say the
  equity market is closed; the closure itself is shown by the COTAHIST files.
- **Third party, not official** (stored only as the product's input): brapi's `stockDividends` for MGLU3, ITUB4, PETR4, VALE3.
- The existence of a COTAHIST daily file was read with HTTP HEAD (2088 requests); "no file" is taken as "no session"
  because it reproduces B3's calendars of 2019-2021 exactly and, for 2011-2016, the exchange's own lists.
- Downloads needed for the real closes and the 2010-2013 sessions: four yearly COTAHIST files (10.4 + 10.9 + 11.9 + 13.3 MB)
  and twelve daily files (3.4 MB), 49.9 MB in all; only 16 quote records and the session dates are stored.
- 2026-11-11: fifteen more yearly files, 1994 and 1996-2009 (5.0 to 10.5 MB each, 110 MB in all), and twelve daily files of
  2014-2019 (0.8 MB), kept in a scratch directory outside the repository; 44 quote records and the session dates of
  1998-2009 are stored (plus the no-session weekdays seen in 1994, 1996, 1997, not compared).
- 2026-11-11, later: the nine remaining yearly files, 1986-1993 and 1995 (5.2 to 8.7 MB each, 57.9 MB), with the user's
  approval of scripted downloads of these public files (relayed by the session lead); with the three already held, the
  session dates of 1986-1997 are stored. `COTAHIST_A1985.ZIP` does not exist (HTTP 404): the series starts in 1986.
- `sources/cotahist.py` notes that B3 says its site data may not be collected automatically, which is why the product only
  parses files the user downloads by hand. The files above were fetched once for this review (and 2088 HEAD requests
  made on 2026-11-10); nothing in the product or in the tests fetches them.
- **Accumulated CDI and the BCB:** the official BCB check of an accumulated CDI stored here is the product of BCB's own
  daily factors (SGS 12), compared month by month with BCB's SGS 4391 and, between two dates, with B3's calculator and
  with BCB's "Calculadora do cidadão" (OFF-CDI-ACCUM-BCB). The calculator answers only to a form submission: it was
  submitted on 2026-11-11 for fourteen windows (two dates, the amount 1000,00, 100% of the CDI; fifteen requests, a few
  seconds apart) after the user approved it, as relayed by the session lead.
- **BM&F before the 2008 merger:** no official BM&F trading calendar or holiday notice could be retrieved (the exchange's
  legacy by-date pages answer with an error, the Internet Archive index of bmf.com.br was not searchable for calendar
  pages, a web search found nothing from the period). `futures.is_trading_day` before 2008 is therefore validated against
  Bovespa's cash-equity sessions only. An indication, not a case: two BCB series that appear to come from BM&F (SGS 4 and
  7806; their metadata could not be retrieved, so what they are is not established) carry values on the São Paulo
  holidays, on 24 Dec and on the year's last business day when Bovespa was closed, up to January 2006, and none on those
  days from November 2006 on.

### Still open (not fetched: do not call these "validated against official data")

- **B3 sessions before 1998 are not modelled, on purpose.** The quote files of 1986-1997 were read and compared
  (OFF-B3-SESSIONS-BEFORE-1998): the old regime differs in every year, in ways a list of closures cannot express before
  1991 (sessions on calendar holidays), so the limit is recorded as `futures.SESSIONS_VALID_FROM` instead of 22 more
  explicit dates for 1991-1997. No exchange calendar text was retrieved for any year before 2011.
- **BM&F's own calendar before the 2008 merger**: not retrievable (see "Provenance"); for 1998-2007 the sessions are
  Bovespa's, while `futures.is_trading_day` is the product's one calendar for both.
- **National holidays before 2001** are not in ANBIMA's list: for 1998-2000 the tests use the holidays computed from the
  laws (checked against ANBIMA's list of 2001-2023), and the exchange was closed on every one of them.
- **Corporate actions beyond MGLU, ITUB, PETR, VALE** (brapi answers without a key exist only for these four test tickers, so
  a reverse split of OIBR or IRBR could be fetched from B3 but not run through the product's input). Not searched for
  net-zero or mis-listed events: every other issuer. Petrobras's bonus of 1994 was looked at (167.00 on 1994-03-25, open
  132.00 on 03-28: consistent with 1.333 in a month of 40% inflation) but is not a case. ITUB3, PETR3, VALE5 are checked on
  B3's numbers only (no provider answer without a key).
- **CDI as rates outside Dec 2014-Jan 2017, Dec 2019-Jan 2021 and Dec 2023-Jan 2025** (the yearly day counts go back to
  2001). The BCB calculator was consulted for the fourteen stored windows only.
- **PTAX** beyond 8-15 Feb 2024 (USD, EUR) and 26 Dec 2024-3 Jan 2025 (USD, EUR, JPY, GBP, CHF, CAD, AUD); DKK, NOK, SEK.
- **ANBIMA holidays before 2001 and after 2050.**
- **NYSE unscheduled closures** (days of mourning): in none of the published tables; 2023 and 2025 are schedules published in
  advance.
- **Easter of 1943, 2000, 2285** (CAL-EASTER; the eight years inside 2001-2050 are checked against ANBIMA's Good Friday).
- **Haug and Hull textbook values** (OPT-HAUG-*, OPT-HULL-*): books, with no legitimately accessible online publication;
  they stay `published_reference`, recalled offline, and the Haug prices are reproduced by the quadrature of OPT-QUADRATURE.
  The **normal quantiles** of VAR-PARAM: NIST publishes them online to 3 decimals only (OFF-NORMAL-QUANTILES); the 10-digit
  values stay recalled and recomputed.
- The STN worked examples for bonds are validated in `test_tesouro.py`, not here.

## Conventions the corpus pins

- **Listed events that did not change the share:** `brapi.NET_ZERO_EVENTS` holds the (ISIN, last cum date) pairs whose
  listed factor B3's own prices contradict by showing no change of unit: ITUB3/ITUB4 2011-10-31 and Vale ON/PN 1997-04-18.
  The product keeps the row with factor 1 and the listed factor in `factor_listed`.
- **Share events:** factor = new shares per old share; the event date is the last cum date; a bar or a proceed dated on
  or before it is pre-event (÷ factor). Only DESDOBRAMENTO, GRUPAMENTO and BONIFICAÇÃO are share events. (B3 publishes
  splits and bonuses as a percentage of new shares per share held and reverse splits as the ratio; brapi converts.)
- **Proceeds:** reinvested at the close of the ex date (the session after the last cum date). **JCP is gross** (before
  the 15% IRRF) in TRA, TR series and DVDCAL, as `totalreturn.py`, `fields.py` (DIV) and the contracts metadata say.
  The ledger stores the amount the user types and applies no withholding.
- **DU:** business days in `[start, end)`; Carnaval, Good Friday and Corpus Christi are non-business days; Nov 20 from
  2024. B3 has no session on Dec 24 and on the year's last business day, which still count as DU.
- **B3 sessions:** from 2022 B3 trades on São Paulo's local holidays (25 Jan, 9 Jul, 20 Nov until it became national
  in 2024). Before 2022 it did not, except in 2020 (9 Jul and 20 Nov traded); 12 Jun 2014 (World Cup opening, a municipal
  holiday) was closed too. 20 Nov was a session until 2003; Holy Thursday was closed in 1998 and 1999. The product lists the 48 confirmed closures
  of 1998-2021 in `futures.SP_CLOSURES` (explicit dates, not a rule; C10-B2); before 1998 they are not modelled:
  `futures.SESSIONS_VALID_FROM` (1998-01-01) is the first day from which the function is the exchange's calendar. 24 Dec and
  the year's last business day were closed in every year from 1986 on.
- **Accumulated CDI between two dates:** the start date's rate is included and the end date's excluded, in BCB's calculator,
  in B3's and in the product alike (13→14 Dec 2023 is the rate of the 13th): the same two dates mean the same window.
- **CDI:** the SGS 12 rate of a business day accrues into the next day, so a revision of day d's rate never moves the
  index on d. *Product convention* (RT-CDI-TIMING): on a calendar that also has non-Brazilian dates, Friday's rate shows
  on the next date of that calendar, e.g. Carnaval Monday.
- **DI1 DV01:** *product convention* (RT-DI1-PU): the analytic derivative PU × (DU/252)/(1+i) × 1e-4, not a 1 bp
  bump-and-reprice (they differ by convexity, ~0.01% at 1 year).
- **LTN PU:** truncated to 6 decimals (STN T-6), not rounded: RT-LTN's 1-year case gives 892.857142 where rounding
  would give 892.857143; the 130-DU case gives 943.212939 (exact 943.2129399…).
- **TWR:** external flows at the start of the day; dividends/JCP are return, deposits/withdrawals (conta) or new buys
  (carteira) are not. **MWR:** XIRR, Actual/365, like Excel.
- **VaR/ES:** positive loss fractions; historical k = ⌈n(1−c)⌉ with a guard against float noise (100 × 0.05 must be 5;
  the test compares `risk.tail_k` with exact rational arithmetic over a set of n and c); parametric zero-mean normal;
  √h scaling.
- **Rebalancing:** turnover = ½ Σ|Δw| including cash (the initial purchase from cash is 1.0 and is excluded from the
  metrics); costs are bps × traded notional, paid out of the portfolio (fixed point).

## Tolerances

Per metric, in each case's `tolerance_reason`. In short: exact for dates, counts and invariance (same float operations
in the same order); 1e-12 absolute/relative for a few float operations; 1e-10 relative for sums of ~100 products
(VaR portfolio); 1e-9 × max(1, |value|) for BSM prices/greeks against the reference (two N() implementations);
1e-10 × max(1, price) against the Simpson quadrature (6400 steps; observed 6.4e-13) and 2e-6 × max(1, |greek|) against
its finite differences (observed 1.4e-7);
1e-6 on implied volatility (the solver stops at 1e-8 in price; vega ≥ 0.01 kept); half a unit of the last published
digit for published values (Haug 5e-5, Hull 0.005 on prices; B3's 8-decimal DI factor 5e-9; BCB's 2-decimal monthly and
annualised CDI 0.005 pp; BCB's 4-decimal EUR parity 5e-5 plus 2.2e-5 for the rounding of the two rates it is rebuilt
from); 1e-9 on the LTN PU against the hand value truncated to 6 decimals (one unit of the 6th decimal, truncation vs
rounding, fails it; checked by replacing `bonds.trunc` in memory with no truncation and with `round`); 1e-6 on CA-06
because `totalreturn.analyse` rounds its series to 6 decimals; 1e-8 on the Excel XIRR example (Excel's own iteration
tolerance).

## Independence review (2026-11-10, K3-corpus)

Every case was re-read against the product code; a sample was recomputed from first principles outside the product
(Simpson integration for N() and for the option prices, bisection for the normal quantiles and the XIRR, exact
fractions and 50-digit decimals for the hand values). No expected value turned out to be pasted product output. Weak
spots found and closed:

| Where | Weakness | Now |
|---|---|---|
| RT-LTN | The test's `trunc6` was the product's `bonds.trunc` line for line (`Decimal(repr(x)).quantize(…, ROUND_DOWN)`), and the second settle date took its expected value from that helper applied to the same float expression as the product. | Both values are hand numbers in the case (892.857142, 943.212939), re-derived in 50-digit decimal arithmetic and truncated by integer floor. |
| CAL-B3-SESSIONS | "synthetic", and its derivation was the rule documented in `futures.is_trading_day`: the expectation restated the product. | Official: every expected value is asserted against B3's and ANBIMA's fetched calendars. |
| CAL-BR-HOLIDAYS, CAL-EASTER | "official"/published but typed from memory and derived by the same Easter offsets as the product. | The four yearly lists are asserted equal to ANBIMA's fetched list; Easter of the eight years inside 2001–2050 is ANBIMA's Good Friday + 2. |
| OPT-GRID | The reference shares the closed form (d1/d2 and the textbook greek formulas) with the product: independent only in N(). | OPT-QUADRATURE prices the grid with no closed form; OPT-GREEKS-FD takes the greeks as numerical derivatives of that price (sign and unit of theta, rho, vega; the q terms). |
| PIT-BTST-ENGINE (screens) | The DY/MOM invariance had no non-vacuity check: a DY screen that ignored every proceed passed it. | A proceed dated the session before R must add amount / close to the DY score, one dated R nothing; a close at the end of the momentum window must scale 1 + MOM by the same factor. |
| VAR-PORTFOLIO | The reference took k with `ceil(round(n(1−c), 9))`, a float guard of the same kind as the product's. | k from exact rational arithmetic; `risk.tail_k` compared with it over 44 (n, c) pairs. |
| MWR-EXCEL-XIRR | Recalled offline; "an independent bisection in a scratch script". | The published table is fetched and stored; the bisection runs in the test. |
| `official` class | Three "official" cases, none fetched; nothing stopped a case from claiming a live source. | `retrieved` + `fixtures`, enforced by `test_corpus_meta`. |

Mutation check (product functions replaced in memory, no file edited; each run must fail the named tests): 20 Nov
removed from / added to the wrong years, Corpus Christi dropped; the CDI rate of day d accruing on d, one rate lost;
PTAX ask/bid swapped, no carry over holidays; a session on 24 Dec or on the year's last business day; São Paulo
closures kept after 2021 or applied to 2020; the share factor inverted, the event date read as the ex date; theta per
day; a price off by 1e-8; the LTN PU rounded or not truncated; a DY screen blind to proceeds. All were caught. The
right change for C10-B2 (closures before 2022 except in 2020) makes the expected failure an unexpected success and
breaks nothing else.

Second batch, same method: a date added to `futures.SP_CLOSURES` without a stored row, or 12 Jun 2014 removed; the share
factor inverted, bonuses not restated, the event applied on the cum date (real closes); one CDI rate lost in 2015-2020;
PTAX ask/bid swapped, every bulletin read as a closing; Juneteenth 2021 as an NYSE holiday; VX always on the Wednesday.
All were caught. Neutralising ITUB4's event of 2011 (C10-B3) turns its expected failure into an unexpected success and
breaks nothing else.

Third batch: Holy Thursday 1998 removed from `futures.SP_CLOSURES`, 20 Nov 2003 added, no rule for the year's last
business day; Vale 1997 removed from `brapi.NET_ZERO_EVENTS`, a real split added to it; provider-only events ignored.
All were caught. Moving the two ITUB4 rows to their last cum dates (C10-B4) or giving Vale's 1996 event the factor 0.008
(C10-B5) turns the matching expected failure into an unexpected success and breaks nothing else.

Fourth batch: `futures.SESSIONS_VALID_FROM` moved to 1997, an explicit closure added before it; the end date's rate
included in the accumulated CDI, one rate lost. All were caught.

## Product bugs found by the corpus

| Id | Finding | Status | Test |
|---|---|---|---|
| C10-B1 | `markethours.nyse_holidays` treated Juneteenth as an NYSE holiday in every year (NYSE first closed for it on 2022-06-20), so 2021-06-18, 2020-06-19 and 2015-06-19 came out as holidays, `sources.cboe.vx_expiry` gave Tuesdays for the May 2021/2020/2015 VX contracts, and `optstrat.us_sessions` undercounted those days. | Fixed 2026-11-10 (Juneteenth added from 2022 only). | `test_corpus_calendars.NyseCalendarTest` (regression) |
| C10-B2 | `futures.is_trading_day` answered True on national business days when the exchange did not trade: 48 dates in 1998-2021 (São Paulo's 25 Jan, 9 Jul and 20 Nov when weekdays, with the exceptions the records show: 20 Nov a session until 2003, 9 Jul and 20 Nov 2020 sessions; 12 Jun 2014; Holy Thursday 1998 and 1999). Callers: `markethours`, `monitorflags`, `routines`, `gmm`, `curveanalytics`, `breadth`, and the futures last-trade/roll dates. DU and CDI are not affected (national business days). | **Fixed**, in three steps: `futures.SP_CLOSURES` lists the 5 days of 2019 and 2021 (B3's calendars, 2026-11-10), the 20 days of 2010-2018 (COTAHIST and archived calendars, 2026-11-10) and the 23 days of 1998-2009 (yearly COTAHIST files, 2026-11-11). Explicit dates, not a rule; before 1998 not compared; BM&F's pre-2008 calendar not retrieved. | `test_corpus_official.B3SessionsOfficialTest`, `test_corpus_official_more.B3Sessions2010To2018Test`, `test_corpus_official_old.B3Sessions1998To2009Test` (regressions; the last requires `SP_CLOSURES` to equal the stored dates) |
| C10-B3 | ITUB4 (and ITUB3 if its event list is the same): brapi's `stockDividends`, like B3's own events answer, carries a GRUPAMENTO of factor 0.01 with last cum date 2011-10-31 and not the simultaneous split back. The product applies it as a real 100:1 reverse split, so raw closes and declared proceeds dated on or before 2011-10-31 come out 100 times too large wherever brapi's share events are applied (`totalreturn.to_current_units` on COTAHIST bars, `brapi.restate_dividends`, `quantdata.restate_divs`: TRA, DVD/DY history, BTST/FACT series before November 2011). B3's quotes: 32.73 on 2011-10-31, 32.13 on 2011-11-01. | **Open.** Not a convention error (the row is in the official list too): needs a price-continuity check against as-traded closes or a list of net-zero events. Other tickers with a one-legged event were not searched. | `test_corpus_official_more.B3FactorsMoreTest.test_itub4_2011_reverse_split_had_no_net_effect` (`expectedFailure`) **Fixed 2026-11-11**: `brapi.NET_ZERO_EVENTS` lists the two ITUB classes (ITUB3 confirmed too: 28.06 on 2011-10-31, 27.49 on 2011-11-01 in COTAHIST_A2011); `brapi.share_event_item` keeps the event with factor 1 and the listed factor in `factor_listed`, at both places where brapi events enter (stats_api.h_events, brapi quote). A list of confirmed events, not a rule: other tickers were not searched for the same pattern. |
| C10-B3b | Vale's BONIFICACAO of 100% listed (by B3 and brapi) with last cum date 1997-04-18 did not change the share's unit: ON closed 29.95 on 1997-04-18 and 29.90 on 1997-04-22, PN 26.10 and 25.75. The product applied factor 2, halving VALE3 closes and proceeds dated on or before it. | **Fixed 2026-11-11**: the two (ISIN, date) pairs added to `brapi.NET_ZERO_EVENTS`. The note `share_event_item` attaches ("reverse split and split in the same act") does not describe this event and should be generalised (not done: only the set was in scope). | `test_corpus_official_old.B3RealPricesOlderTest.test_vale_1997_bonus_did_not_change_the_share`, `test_net_zero_events_are_exactly_the_stored_ones` |
| C10-B4 | Two of brapi's ITUB4 bonus rows (marked "manual"; not in B3's events answer) carry the first ex session in `lastDatePrior`: 2007-10-01 (factor 2) and 2008-06-02 (factor 1.25). B3's quotes show the events one session earlier (92.15 on 2007-09-28, 47.40 on 2007-10-01 with the ex marker; 50.46 on 2008-05-30, 38.60 on 2008-06-02). The product restates the ex session itself and any proceed with that last cum date once too often. | **Open.** A date correction, which `NET_ZERO_EVENTS` cannot express. Effect limited to those two sessions (the share traded as ITAU4 then). | `test_corpus_official_old.B3RealPricesOlderTest.test_itub4_misdated_events_restate_the_ex_session` (`expectedFailure`) **Fixed 2026-11-11**: `brapi.MISDATED_EVENTS` moves the two rows to the real last cum session (listed date kept in `date_listed`); the test is no longer an expected failure. |
| C10-B5 | Vale's GRUPAMENTO listed (by B3 and brapi) with last cum date 1996-04-10 has factor 0.1; B3's prices show 0.008 (PN 146.00 per thousand on 1996-04-10, 18.25 a share on 1996-04-11). The product restates VALE3 closes and proceeds dated on or before it 12.5 times too small. | **Open.** Needs a corrected factor, which `NET_ZERO_EVENTS` cannot express. | `test_corpus_official_old.B3RealPricesOlderTest.test_vale_1996_listed_factor_is_not_the_one_the_prices_show` (`expectedFailure`) **Fixed 2026-11-11**: `brapi.FACTOR_CORRECTIONS` gives both Vale classes the factor the prices show (0.008), listed factor kept in `factor_listed`; the test is no longer an expected failure. |

A newly found gap is recorded here and its test marked `expectedFailure` with a reason naming the bug; when the fix
lands the decorator is removed (an unexpected success fails the suite).

## Not covered (and why)

- **What is listed under "Still open"** above: values not fetched.
- **NYSE special closures** (national days of mourning) and early closes: not modelled by `markethours`, documented there.
- **B3 late opening on Ash Wednesday** (13h): the day is a session; the hours are not part of the corpus.
- **Taxes:** no IRRF/IR is modelled anywhere (documented in BTST/RBT/PLAN); the corpus only pins "gross".
- **Bonus shares cost basis:** the ledger handles a bonificação as a `SPLIT` with ratio 1.1, so the total cost is
  unchanged; Brazilian tax rules give bonus shares the capitalised value per share as cost. Out of scope (no tax module).
