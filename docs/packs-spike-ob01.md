# OB-0.1 spike: third-party packs under the embedded Python (2026-11-10, session w5-packs)

Plan: `docs/openbb-implementation-plan.md` §1. Everything ran in `%LOCALAPPDATA%\PersonalBB-Dev\spike-ob01` (a copy of
`apps/desktop/src-tauri/python`, wheels and `--target` dirs there); the real `%LOCALAPPDATA%\PersonalBB` was not touched.

## Method
1. `pip download --only-binary=:all: --python-version 3.13 --platform win_amd64 --implementation cp --abi cp313
   --abi abi3 --abi none` of `numpy pandas scipy statsmodels patsy pydantic matplotlib pip` from PyPI (the resolver
   picks the dependency closure; nothing added by hand).
2. Copy of the embeddable **Python 3.13.17** (`._pth` unchanged: no `site`, no `pip`, `PYTHONPATH` ignored) runs pip
   straight from its wheel: `python.exe -I pip-26.3-py3-none-any.whl/pip install --isolated --no-input
   --disable-pip-version-check --only-binary=:all: --no-index --find-links <wheelhouse> --target <dir> …`.
3. A check script inserts the pack dirs into `sys.path`, imports, runs a computation per pack and times cold imports.

## Results
- **pip from the wheel works** under the embedded interpreter with `-I` (no `ensurepip`, no `site` needed).
  Install time from the local wheelhouse: `schema` 3 s, `analysis` 34 s, `plots` 13 s.
- **DLLs load with a plain `sys.path` insert**: numpy/scipy ship OpenBLAS (`numpy.libs/libscipy_openblas64_…dll`,
  20 MB) and the MSVC runtime through delvewheel's own `add_dll_directory` patch; a 300×300 `det`, `scipy.stats.shapiro`,
  statsmodels OLS and `coint_johansen` ran. `packs.activate()` still calls `os.add_dll_directory` for `*.libs` folders
  as a second line.
- **matplotlib**: `Agg` renders a PNG; the font cache goes wherever `MPLCONFIGDIR` points, so the worker must set it to
  a folder under the packs dir before the first import (otherwise `%USERPROFILE%\.matplotlib`).
- **Cold import** (first run after install / warm): `pydantic` 0.03 s; `numpy` 0.12 s; `pandas` 1.1 s;
  `scipy.stats` 2.0 s; `statsmodels.api` 2.6 s / 1.6 s; `matplotlib` 0.4 s. → import only inside the function
  (`packs.require`), never at module top level or at worker boot.
- statsmodels 0.15 `coint_johansen` emits `ComplexWarning` (eigenvalues come back complex with zero imaginary part under
  numpy 2.5); the wrapper must take the real part explicitly and check it.

## Versions, sizes, licences (wheels for cp313-win_amd64, PyPI)
| Pack | Distribution | Version | Wheel MB | Unpacked MB | Licence |
|---|---|---|---|---|---|
| schema | pydantic | 2.14.3 | 0.5 | 2.0 | MIT |
| schema | pydantic-core | 2.50.4 | 2.3 | 6.1 | MIT |
| schema | annotated-types | 0.8.0 | 0.01 | 0.04 | MIT |
| schema | typing-extensions | 4.16.0 | 0.05 | 0.2 | PSF-2.0 |
| schema | typing-inspection | 0.4.5 | 0.01 | 0.1 | MIT |
| analysis | numpy | 2.5.4 | 12.6 | 41.9 | BSD-3-Clause AND 0BSD AND MIT AND Zlib AND CC0-1.0 (bundles OpenBLAS, BSD-3) |
| analysis | pandas | 3.1.1 | 10.7 | 39.1 | BSD-3-Clause |
| analysis | scipy | 1.18.1 | 36.6 | 107.9 | BSD-3-Clause (bundled libs listed in the wheel) |
| analysis | statsmodels | 0.15.0 | 11.3 | 39.9 | BSD-3-Clause |
| analysis | patsy | 1.0.3 | 0.2 | 0.8 | BSD-2-Clause |
| analysis | python-dateutil | 4.0.0 | 0.1 | 0.3 | BSD-3-Clause |
| analysis | tzdata | 2026.6 | 0.3 | 0.6 | Apache-2.0 |
| analysis | packaging | 26.3 | 0.1 | 0.5 | Apache-2.0 OR BSD-2-Clause |
| analysis | formulaic ¹ | 1.2.2 | 0.1 | 0.4 | MIT |
| analysis | interface-meta ¹ | 2.0.1 | 0.02 | 0.03 | MIT |
| analysis | narwhals ¹ | 2.28.0 | 0.5 | 2.1 | MIT |
| analysis | wrapt ¹ | 2.5.2 | 0.1 | 0.5 | BSD-2-Clause |
| analysis | typing-extensions | 4.16.0 | (shared) | | PSF-2.0 |
| plots | matplotlib | 3.11.2 | 9.3 | 23.3 | PSF-based Matplotlib licence |
| plots | contourpy | 1.4.0 | 0.2 | 0.6 | BSD-3-Clause |
| plots | cycler | 0.12.1 | 0.01 | 0.03 | BSD-3-Clause |
| plots | fonttools | 4.68.0 | 2.5 | 12.1 | MIT |
| plots | kiwisolver | 1.5.1 | 0.1 | 0.2 | BSD-3-Clause |
| plots | pillow | 13.0.0 | 7.3 | 14.9 | MIT-CMU (HPND) |
| plots | pyparsing | 3.3.3 | 0.1 | 0.5 | MIT |
| (installer) | pip | 26.3 | 2.0 | — | MIT |

¹ New in statsmodels 0.15: it requires `formulaic` (formula engine), which pulls `interface-meta`, `narwhals` and
`wrapt`. They are part of statsmodels' resolved closure, not separate choices.

| Pack | Wheels MB | On disk after install MB |
|---|---|---|
| schema | 2.8 | 8.4 |
| analysis | 72.8 | 234 |
| plots (uses analysis' numpy/dateutil/packaging) | 19.6 | 52 |
| **wheelhouse total** (25 wheels incl. pip) | **97.2** | — |

## Installer size
- Current installer (`PersonalBB_0.1.0_x64-setup.exe`, built 2026-11-10 01:02): **14.1 MB**.
- Wheelhouse compressed with LZMA preset 9e (what NSIS uses; wheels are already deflated, so it barely shrinks):
  **95.8 MB**.
- **Estimate: ≈ 110 MB** installer with all three packs bundled (D1) — under the 150 MB threshold, so `plots`,
  scipy and statsmodels stay in the wheelhouse. Install folder grows by the 97 MB wheelhouse; installing every pack uses
  ≈ 295 MB more under `%LOCALAPPDATA%\PersonalBB\packs`. The real number is printed by `package.ps1` after OB-0.4.

## Design consequences for OB-0.2–0.4
- One folder per pack; `plots` declares `requires: ["analysis"]` and installs only its own wheels (`--no-deps` from the
  lock list), so numpy is not duplicated (a resolver install of `plots` alone duplicated numpy: 129 MB).
- Install from the lock's explicit wheel list with `--no-deps --require-hashes`, never by resolving at install time.
- `MPLCONFIGDIR` set by `packs.activate()` to `<packs>/_mplcache`.
