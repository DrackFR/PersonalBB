# sidecar/native: Rust kernels for the worker

An optional Python extension (`personalbb_worker._pbbnative`, PyO3, abi3 for Python ≥ 3.12) with Rust twins of the
worker's slowest pure-Python loops. The Python code stays the reference and the fallback: `personalbb_worker/native.py`
uses the extension only when it is built, loads, and has the expected `ABI_VERSION`; `PERSONALBB_NATIVE=0` turns it off.

| Kernel (Rust) | Python twin | Used by |
|---|---|---|
| `GarchSeries.nll` | `garch.nll` | `garch.fit` → GARCH, VOLS, CHART bands, RBT, RISK, VTGT, regime map… |
| `hmm_kmeans` | `regimes._kmeans_rounds` | `regimes.kmeans_init` → `regimes.fit` |
| `hmm_em` | `regimes._em` | `regimes.fit` → REGM, RBT, draw signals, exposure, hypotheses, regime map… |

Measured on synthetic data (2026-11-10, this PC): `garch.fit` on 2,520 returns 116 → 7 ms; `regimes.fit` k = 4 on 2,520
returns 903 → 29 ms; a full RBT run (MA + HMM + GARCH vol target, expanding refits, walk-forward, Monte Carlo) 16.1 → 1.7 s;
outputs identical except the `elapsed_ms` timing field.

## Rules

- **Bit-identical results.** Each kernel keeps the Python evaluation order; `py_sum` reproduces CPython ≥ 3.12 `sum()`
  (Neumaier), `ln` / `exp` / `powf` go to the same C runtime functions CPython calls, and the same inputs raise the same
  exceptions. `sidecar/tests/test_native.py` compares the two with exact equality (it is skipped when the extension is
  not built: the Linux CI job; the Windows job builds it).
- **Change both together.** Editing a Python twin without its Rust kernel makes the parity tests fail wherever the
  extension is built. Bump `ABI_VERSION` (here and in `native.py`) when a signature or a result changes.
- **Release the GIL** (`py.detach`) around the numeric work, never around code that touches Python objects.
- **No new crate** without the user's yes (`CLAUDE.md` §3); licenses go in `docs/dependencies.md`.

## Build

```
powershell -File scripts\build-native.ps1
```

Cargo output goes to `%LOCALAPPDATA%\PersonalBB-Dev\cargo-native`; the result is copied to
`sidecar/src/personalbb_worker/_pbbnative.pyd` (git-ignored). `scripts/package.ps1` runs the same build, checks the
module loads in the embedded Python and signs it when signing is configured (`-NoNative` skips it). Rust unit tests:
`cargo test --locked` here (needs `python3.dll` on PATH on Windows).
