# sidecar/native: Rust kernels for the worker

An optional Python extension (`personalbb_worker._pbbnative`, PyO3, abi3 for Python ≥ 3.12) with Rust twins of the
worker's pure computation. The Python code stays the reference and the fallback: `personalbb_worker/native.py`
uses the extension only when it is built, loads, and has the expected `ABI_VERSION`; `PERSONALBB_NATIVE=0` turns it off.

One Rust file per worker module, each behind a Cargo feature of the same name (all on by default):

| File | Routed kernels (Python twin in the module of the same name) | Stays in Python |
|---|---|---|
| `garch.rs` | `GarchSeries.nll` / `.fit` (likelihood, start grid + both Nelder–Mead passes), `garch_filter_next`, `garch_realised`, `garch_histogram`, `garch_analyse_core`, `garch_vol_state_core` | generic `nelder_mead(f)`, `round()`, store, handlers |
| `regimes.rs` | `hmm_kmeans`, `hmm_em`, `regimes_prepare`, `regimes_kmeans_start`, `regimes_init_params`, `regimes_viterbi`, `regimes_summary` | labels, `round()`, cache, handlers |
| `perfstats.rs` | `perfstats_summary`, `_drawdowns`, `_monthly`, `_rolling` | — |
| `techind.rs` | every indicator (`techind_sma` … `techind_pivots`, 34 kernels; composites call the Rust basics) | study registry, parameter checks, pivot period keys |
| `calendar_br.rs` | `calendar_br_business_days` (span ≥ 4 days), `calendar_br_add_business_days` (n ≥ 3); dates cross as ordinals | single-date calls (`is_business_day`, `easter`, `holidays`): slower through the call |
| `bonds.rs` | `bonds_pv`, `bonds_pv_totals`, `bonds_bisect`, `bonds_dus` | the STN `Decimal` truncation arithmetic (no exact twin without a big-number crate), cash-flow dates |
| `dcf.rs` | `dcf_fcff_sensitivity`, `dcf_fcff_solve`, `dcf_rim_sensitivity`, `dcf_rim_solve` | facts, point-in-time data, shares, cases, messages, the main/scenario runs (row dicts), medians |
| `dcfmc.rs` | `dcfmc_value`, `dcfmc_simulate` (draws with `pyrand.rs`), `dcfmc_summary` | `statistics.stdev` / `fmean` (exact-fraction arithmetic), tornado glue |
| `risk.rs` | `risk_analyse_core`, `risk_cov_matrix`, `risk_corr`, `risk_euler`, `risk_align`, `risk_common_dates`, `risk_n_since`, `RiskSpans.z`, `risk_garch_core`, `risk_sample_z` | `NormalDist`, `stats.regress`, `performance.*`, holdings, handlers |
| `backtest.rs` | `backtest_simulate`, `backtest_metrics`, `backtest_schedule`, `backtest_on_calendar`, `backtest_yearly`, `backtest_sample_var` | optimiser calls, screens, handlers |
| `rulebt.rs` | `rulebt_sma`, `_log_returns`, `_ewma_sigma`, `_refit_points`, `_garch_paths`, `_clip_bounds`, `_forward_states`, `_directions`, `_targets`, `_simulate`, `_sortino`, `_held_stats`, `_hist`, `_mc_paths`, `rulebt_wf_runs` / `RulebtWfRuns.select` / `RulebtWfRuns.trials` (walk-forward trials: Sharpe per configuration, PBO via `overfit.rs`) | bars, cache, parsing, rule text, dict assembly |
| `overfit.rs` | `overfit_moments` (behind `psr`, `min_track_record`, `deflated_sharpe`, `analyse`), `overfit_pbo_cscv` (block sums, seeded split sample, CSCV loop, degradation) | `NormalDist` cdf / inv_cdf, `expected_max_sharpe`, route parsing and readings |
| `atlas.rs` | `atlas_ols` = twin of `nefin.ols` (with `optimiser.inverse` / `solve`, `nefin.newey_west`, `nw_lags`), routed from `atlas._ols`; `False` where `nefin.ols` returns None | `scenarios.align` / `resample_last` (dates, dicts), phase and sector tables, `statistics.median` |
| `factorbench.rs` | `factorbench_stats` = `factorbench.factor_stats` (`ranks`, `pearson` with `math.fsum`, `spearman`, `buckets`, turnover, rank autocorrelation), routed from `factorbench._kernel` | summaries, overfitting glue, data loading |

Shared: `pyfloat.rs` (CPython float semantics: `py_sum`, `py_fsum` = `math.fsum`, `py_fpow` = `float_pow`), `pyrand.rs`
(twin of `random.Random(int seed)`: `random`, `gauss`, `randrange`, `sample(range(n), k)`, same stream draw for draw). Some kernels are exported and parity-tested but not routed, because the list
conversion costs more than the Python code at realistic sizes (single-value helpers such as `garch_quantile`,
`risk_span_sigma`, `dcf_project`, `calendar_br_is_business_day`); the module's Python file says which.

Measured on synthetic data (2026-11-11, this PC, 2,520 points unless noted; Python → Rust): all 27 computable studies
through `techind.run_study` 172 → 5.1 ms; `perfstats.rolling` 103 → 10.7 ms; `business_days` over 10 years
1.5 → 0.0025 ms; `bonds.yield_from_price` NTN-B 2060 6.1 → 0.23 ms; `dcf.evaluate` FCFF 2.1 → 0.19 ms; DCF Monte
Carlo (2,000 draws) 23.5 → 1.5 ms; `risk.analyse` (20 tickers) 108 → 47 ms; `backtest.simulate` (20 tickers)
4.9 → 1.8 ms; `garch.fit` 87 → 3.8 ms; `regimes.fit` k = 4 ≈ 900 → 9.8 ms; RBT run with HMM + GARCH vol target, Monte
Carlo and walk-forward 5.5 s → 0.19 s.

N04 (2026-11-17, same PC, Python → Rust including the list conversion): `overfit.pbo_cscv` 1,000 rows × 200
configurations × 16 blocks 440 → 18 ms (2,520 × 50: 392 → 16 ms; 5,000 × 100 × 12: 417 → 32 ms); `overfit.moments`
2,520 returns 0.93 → 0.22 ms; `overfit.analyse` with a 1,000 × 200 matrix 456 → 20 ms; ATLAS regressions, 60 names ×
2,520 days, daily 4.0 s → 0.58 s and weekly 0.85 → 0.37 s (the rest is `scenarios.align`, Python dates); factor bench
`factor_stats`, 8 signals × 120 months × 150 names × 4 horizons 809 → 88 ms; RBT walk-forward trials (144
configurations × 2,520 days: Sharpe per configuration + PBO) 521 → 24 ms. Measured and left in Python (the conversion
eats the gain or the work is dict/str/datetime bound): `qrank.score` (150 names × 16 metrics 9.7 ms, of which the
numeric part 2.7 ms, `rank_rows` 1.2 ms), `krnsx.tone_series` (32 ms, `krns.bank_tone` datetime parsing),
`krnsx.reactions` 0.4 ms, `argos.price_facts` 0.05 ms, `forensic.compute` 1.1 ms (12 years).

## Rules

- **Bit-identical results.** Each kernel keeps the Python evaluation order; `py_sum` reproduces CPython ≥ 3.12 `sum()`
  (Neumaier), `ln` / `exp` / `powf` go to the same C runtime functions CPython calls, and the same inputs raise the same
  exceptions. `sidecar/tests/test_native.py` and `test_native_<module>.py` compare the two with exact equality (skipped
  when the extension is not built: the Linux CI job; the Windows job builds it).
- **Decline rather than guess.** A kernel returns `None` for input it cannot twin exactly (an int or bool in a float
  series, a NaN reaching a sort, a case where Python raises or returns a complex number) and the caller runs the Python
  reference, which gives the exact result or the exact exception.
- **Change both together.** Editing a Python twin without its Rust kernel makes the parity tests fail wherever the
  extension is built. Bump `ABI_VERSION` (here and in `native.py`) when a kernel is added or a signature or result
  changes: callers look kernels up directly, so a build of the right ABI must have all of them.
- **Release the GIL** (`py.detach`) around the numeric work, never around code that touches Python objects.
- **No new crate** without the user's yes (`CLAUDE.md` §3); licenses go in `docs/dependencies.md`.

## Build

```
powershell -File scripts\build-native.ps1
```

Cargo output goes to `%LOCALAPPDATA%\PersonalBB-Dev\cargo-native`; the result is copied to
`sidecar/src/personalbb_worker/_pbbnative.pyd` (git-ignored). `scripts/package.ps1` runs the same build, checks the
module loads in the embedded Python and signs it when signing is configured (`-NoNative` skips it). Rust unit tests:
`cargo test --locked` here (needs `python3.dll` on PATH on Windows). While working on one module,
`cargo build --release --locked --no-default-features --features <module>` compiles that file alone.
