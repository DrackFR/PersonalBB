# Third-party dependencies of the worker

Required by `CLAUDE.md` §3: every dependency the worker ships is listed here with its license, after the user approved
it in a conversation. The Tauri shell's own crates (`apps/desktop/src-tauri/Cargo.lock`) and the UI's npm packages
(`pnpm-lock.yaml`) are pinned in their lock files and not repeated here.

## Python packages (packs)

Approved by the user on **2026-11-09** (decisions **D1** bundle the wheels in the installer, **D2** scipy and statsmodels
included, **D4** the charting library is matplotlib; `docs/openbb-implementation-plan.md` §1, rule in `CLAUDE.md` §3).
Libraries are **packs**: optional, installed per user into `%LOCALAPPDATA%\PersonalBB\packs`, imported lazily through
`packs.require("<pack>")`, never at worker boot (guide: `docs/packs.md`). Versions below are the OB-0.1 spike's
(`docs/packs-spike-ob01.md`), target `cp313-win_amd64` (the installer's embedded Python 3.13.17). Wheel MB / unpacked MB
are measured. **Why not stdlib:** each of these is a large numerical or typing code base (BLAS/LAPACK kernels, the OLS /
cointegration / distribution tests, the plotting stack) that cannot reasonably be rewritten; the formulas that are short
stay in stdlib (ADF, GARCH, optimiser).

**Approval record.** 2026-11-10 — the user approved the libraries this work needs (in conversation: 'Eu explicitamente
aprovo as bibliotecas que você precisar para cumprir suas tarefas'). That covers the 25 distributions below, i.e. the
resolved closure of the approved libraries (pydantic, numpy, pandas, scipy, statsmodels, matplotlib) plus pip as the
installer tool; the SPDX identifiers were checked against the licence file each wheel ships (`THIRD-PARTY-LICENSES.txt`
is generated from those files), not only against PyPI classifiers (several still say just "BSD License").

**`schema`** (2.8 MB download, ≈ 11 MB on disk): strict validation of external data in the functions that use it.

| Distribution | Version | Licence | Wheel / unpacked MB | Why it is there |
|---|---|---|---|---|
| pydantic | 2.14.3 | MIT | 0.5 / 2.0 | schema validation of provider payloads and saved definitions (stdlib `dataclasses` has no validation) |
| pydantic-core | 2.50.4 | MIT | 2.3 / 6.1 | pydantic's Rust core |
| annotated-types | 0.8.0 | MIT | 0.01 / 0.04 | pydantic |
| typing-extensions | 4.16.0 | PSF-2.0 | 0.05 / 0.2 | pydantic, typing-inspection (also in `analysis`) |
| typing-inspection | 0.4.5 | MIT | 0.01 / 0.1 | pydantic |

**`analysis`** (72.8 MB download, ≈ 310–330 MB on disk incl. compiled bytecode): `REG`, `PAIR` (Johansen, Granger, MacKinnon values), `SDIAG`
(Shapiro-Wilk, distribution fits). stdlib could not do these: Johansen, regression diagnostics and the exact
distribution tests are a large numerical code base, and a hand-written version would be unverified.

| Distribution | Version | Licence | Wheel / unpacked MB | Why it is there |
|---|---|---|---|---|
| numpy | 2.5.4 | BSD-3-Clause AND 0BSD AND MIT AND Zlib AND CC0-1.0 (bundles OpenBLAS) | 12.6 / 41.9 | arrays and linear algebra |
| pandas | 3.1.1 | BSD-3-Clause | 10.7 / 39.1 | time-series frames for REG / PAIR input and alignment |
| scipy | 1.18.1 | BSD-3-Clause (bundled libraries listed in the wheel) | 36.6 / 107.9 | `scipy.stats` (Shapiro-Wilk, distributions), optimisation |
| statsmodels | 0.15.0 | BSD-3-Clause | 11.3 / 39.9 | OLS, `coint_johansen`, Granger, diagnostics |
| patsy | 1.0.3 | BSD-2-Clause AND PSF-2.0 (`patsy.compat` is derived from the standard library) | 0.2 / 0.8 | statsmodels formulas |
| python-dateutil | 4.0.0 | BSD-3-Clause | 0.1 / 0.3 | pandas |
| tzdata | 2026.6 | Apache-2.0 | 0.3 / 0.6 | pandas (Windows has no system zoneinfo) |
| packaging | 26.3 | Apache-2.0 OR BSD-2-Clause | 0.1 / 0.5 | statsmodels, pandas version checks |
| formulaic | 1.2.2 | MIT | 0.1 / 0.4 | transitive of statsmodels 0.15 (formula engine) |
| interface-meta | 2.0.1 | MIT | 0.02 / 0.03 | transitive: formulaic |
| narwhals | 2.28.0 | MIT | 0.5 / 2.1 | transitive: formulaic |
| wrapt | 2.5.2 | BSD-2-Clause | 0.1 / 0.5 | transitive: formulaic |
| typing-extensions | 4.16.0 | PSF-2.0 | (shared with `schema`) | transitive |

statsmodels 0.15 added `formulaic`, which pulls `interface-meta`, `narwhals` and `wrapt`: they are part of its resolved
closure, not separate choices (2026-11-09 approval covers statsmodels and what it requires).

**`plots`** (requires `analysis`; 19.6 MB download, ≈ 66 MB on disk; installs only its own wheels, numpy is not duplicated):
statistical charts rendered in the worker (matplotlib `Agg`: regression diagnostics, residual panels). stdlib has no
charting; the SVG the UI draws by hand cannot render these panels.

| Distribution | Version | Licence | Wheel / unpacked MB | Why it is there |
|---|---|---|---|---|
| matplotlib | 3.11.2 | PSF-based Matplotlib licence | 9.3 / 23.3 | rendering |
| contourpy | 1.4.0 | BSD-3-Clause | 0.2 / 0.6 | matplotlib |
| cycler | 0.12.1 | BSD-3-Clause | 0.01 / 0.03 | matplotlib |
| fonttools | 4.68.0 | MIT | 2.5 / 12.1 | matplotlib |
| kiwisolver | 1.5.1 | BSD-3-Clause | 0.1 / 0.2 | matplotlib |
| pillow | 13.0.0 | MIT-CMU (HPND) | 7.3 / 14.9 | matplotlib image output |
| pyparsing | 3.3.3 | MIT | 0.1 / 0.5 | matplotlib |

**Installer tool** (lock section `# tool: pip`, not a pack, never installed into a packs folder):

| Distribution | Version | Licence | Wheel / unpacked MB | Why it is there |
|---|---|---|---|---|
| pip | 26.3 | MIT (its vendored libraries are MIT, BSD, Apache-2.0, ISC, PSF; licence files are in `THIRD-PARTY-LICENSES.txt`) | 2.0 / 6.2 | the embedded Python has no pip; the installer runs it from its wheel (`python -I pip-26.3-py3-none-any.whl/pip install ...`) |

With `package.ps1 -NoPacks` the wheelhouse shipped is only this wheel (+ its licence texts), staged by
`build-wheelhouse.ps1 -PipOnly` in `apps/desktop/src-tauri/wheelhouse-pip`; the PyPI fallback needs it.

**Distribution check:** schema 5 (pydantic, pydantic-core, annotated-types, typing-extensions, typing-inspection) +
analysis 13 incl. typing-extensions (numpy, pandas, scipy, statsmodels, patsy, python-dateutil, tzdata, packaging,
formulaic, interface-meta, narwhals, wrapt) + plots 7 (matplotlib, contourpy, cycler, fonttools, kiwisolver, pillow,
pyparsing) + pip = 25 distinct wheels.

**Microsoft runtime DLLs.** The numpy and pandas wheels contain `msvcp140-*.dll` (Visual C++ runtime) in `numpy.libs/` and
`pandas.libs/`. They are redistributed exactly as shipped inside the PyPI wheels, under Microsoft's Visual C++ runtime
redistribution terms; `THIRD-PARTY-LICENSES.txt` names the files found in each wheel. numpy also bundles OpenBLAS
(BSD-3-Clause) and its licence texts; matplotlib bundles the DejaVu and STIX fonts (`LICENSE_DEJAVU`, `LICENSE_STIX`),
and scipy bundles further libraries (`LICENSE_DOP` and the list in its licence file); all of these texts are included.

Totals: wheelhouse 25 wheels, 92.7 MB (97.2 MB in the spike estimate); installer estimate about 110 MB (alarm threshold
150 MB, `package.ps1` warns); all packs installed use about 295 MB under the user's packs folder.

### How the lock, the wheelhouse and the checks work
- `sidecar/packs/packs.json` is the manifest (packs, import names with version ranges, sizes, licences);
  `sidecar/packs/packs.lock` is generated by `scripts/lock_packs.py` (pip requirements format, exact `==` version and one
  SHA-256 per wheel for `cp313-win_amd64`, cross-checked with PyPI's JSON API). Never edit the lock by hand. A library
  that is not in the lock does not ship.
- `scripts/build-wheelhouse.ps1` downloads exactly the lock's wheels from PyPI (`--require-hashes --only-binary=:all:
  --no-deps`, explicit `--index-url https://pypi.org/simple`, `--isolated`) into the git-ignored
  `apps/desktop/src-tauri/wheelhouse/`, then verifies the folder: no extra file, every SHA-256 equal to the lock. It
  writes `THIRD-PARTY-LICENSES.txt` (every wheel's `.dist-info` licence files plus any `LICENSE*`/`LICENCE*`/`COPYING*`/`NOTICE*`
  file inside the wheel, identical texts printed once, and the list of bundled Microsoft runtime DLLs) into the same folder.
- `scripts/package.ps1` runs it, verifies again (`-VerifyOnly`) and adds the folder as the installer resource
  `wheelhouse` through a temporary `--config` merge file (not in `tauri.conf.json`), and verifies it a third time right
  after `tauri build` (and the copy next to the release exe, when Tauri placed one). `-NoPacks` ships only the pip wheel
  (`build-wheelhouse.ps1 -PipOnly`, staged in `wheelhouse-pip`) so the PyPI fallback can run.
- At install time the worker runs pip from the wheelhouse with `--require-hashes --no-deps --no-index`, verifies the
  imports in a subprocess, and only then moves the folder into place. Nothing installs without the user's click (UI) or
  typed confirmation (`dev.ps1 packs`).
- CI: the Ubuntu job runs the worker with no packs (boot guard); the `packs` job on Windows installs them from the lock
  and runs the whole suite.

### Updating a version
1. Edit the version in `sidecar/packs/packs.json` (and the import range if it changes), run
   `python scripts/lock_packs.py` (rewrites the lock and the manifest's sizes and licences).
2. `powershell -File scriptsuild-wheelhouse.ps1` (stale wheels are removed, new ones downloaded and verified).
3. Run the suite with packs (`docs/packs.md`), update the tables above (versions, licences, sizes), and note the new
   approval if a distribution was added: **a new distribution needs the user's explicit yes first** (`CLAUDE.md` §3).

## Rust crates: worker kernels (`sidecar/native` → `personalbb_worker/_pbbnative`)

Approved by the user on 2026-11-10 (BACKLOG N01): **PyO3**, to build the optional Rust twins of the GARCH likelihood and
the HMM EM as a Python extension (abi3, Python ≥ 3.12). Why not stdlib: the extension boundary with `ctypes` alone means
hand-written pointer signatures where a mismatch corrupts memory silently; PyO3 checks types at the boundary and releases
the GIL safely. Build-only tooling such as maturin is **not** used (`scripts/build-native.ps1` runs plain `cargo`).
Versions are pinned with checksums in `sidecar/native/Cargo.lock` (`cargo build --locked`).

| Crate | Version | License | Why it is there |
|---|---|---|---|
| pyo3 | 0.30.1 | MIT OR Apache-2.0 | direct dependency (features `macros`, `abi3-py312`) |
| pyo3-ffi | 0.30.1 | MIT OR Apache-2.0 | PyO3: C API bindings |
| pyo3-macros, pyo3-macros-backend | 0.30.1 | MIT OR Apache-2.0 | PyO3: `#[pyfunction]` / `#[pyclass]` macros (build time) |
| pyo3-build-config | 0.30.1 | MIT OR Apache-2.0 | PyO3: interpreter detection (build time) |
| target-lexicon | 0.13.5 | Apache-2.0 WITH LLVM-exception | pyo3-build-config (build time) |
| proc-macro2, quote, syn | 1.0.107, 1.0.47, 3.0.10 | MIT OR Apache-2.0 | PyO3 macros (build time) |
| unicode-ident | 1.0.27 | (MIT OR Apache-2.0) AND Unicode-3.0 | proc-macro2 (build time) |
| heck | 0.5.0 | MIT OR Apache-2.0 | PyO3 macros (build time) |
| libc | 0.2.191 | MIT OR Apache-2.0 | pyo3-ffi |
| once_cell | 1.21.4 | MIT OR Apache-2.0 | PyO3 |
| portable-atomic | 1.15.0 | Apache-2.0 OR MIT | PyO3 |

Run `cargo tree --locked` in `sidecar/native` for the exact graph after an update; update this table in the same change.

## UI assets (files copied into the app, no package)

Approved by the user on **2026-11-11** (UI rewrite): **country flags from flag-icons**, copied as plain SVG files. The
package is **not** a dependency: it is not in `package.json` or any lock file, no install script ran, and only the flags
the screens show are shipped. Why not hand-drawn: 39 accurate national flags (coats of arms included) are not worth
redrawing, and emoji flags do not render on Windows.

| Asset | Version | Licence | Where | Size | Why it is there |
|---|---|---|---|---|---|
| flag-icons (github.com/lipis/flag-icons), 4×3 set | 7.6.0 (npm, published 2026-10-15) | MIT (`LICENSE` copied next to the files) | `apps/desktop/public/flags/<cc>.svg` | 39 SVGs, 200,248 bytes (+ LICENSE 1,087 bytes) | `design/marks.ts` `flag()`: CAL country column, CROSS matrix / fixings / converter, WEI index names, CENB section heads |

- **Tarball:** `flag-icons-7.6.0.tgz` from `npm pack flag-icons@7.6.0 --ignore-scripts` (registry
  `https://registry.npmjs.org/flag-icons/-/flag-icons-7.6.0.tgz`), SHA-256
  `99d6feb80562dcaa83700ef184094d7c7b6587cc216b3fab1546cb1643e611a9` (SHA-1 `79668a719f1ca591002ddda20dbe7e364bb96621`, equal
  to the registry's `dist.shasum`). Files taken from `package/flags/4x3/`, byte for byte; none contains script, event
  handlers or external references (checked).
- **Codes (39):** ar au br ca ch cl cn co cz de dk es eu fr gb hk hu id il in is it jp kr mx my nl no nz ph pl ro se sg
  th tr tw us za — the union of the economic-calendar countries (`tradingview_calendar.COUNTRIES`, BR/US official rows,
  UK→gb), the CROSS currencies (PTAX and ECB lists in `fx.py`, mapped currency→country, EUR→eu), the WEI indices
  (`worldmarkets.GROUPS`) and CENB (br, us). `marks.ts` `FLAG_CODES` lists the same codes; any other code shows its two
  letters in a bordered box. Largest files: mx 84.8 kB, es 81.0 kB (coats of arms); the rest are under 7.2 kB.
- **Not in the JS budget:** files in `public/` are copied to `dist/` as they are and loaded as images on demand;
  `scripts/budget.mjs` counts only the boot JavaScript.
- **Updating:** pack the new version into an empty folder, copy only the listed codes, update the version, hash, sizes
  and this list. Adding a flag the screens need is a copy from the same tarball (no new approval); another icon set
  needs one.

**Company logos** (same approval) are **not** bundled and add no dependency: the worker serves the image brapi already
publishes per B3 ticker (`GET /api/logo/<ticker>`, `logos.py`; host `icons.brapi.dev`, listed under brapi in
`docs/sources.md`).

## Dev/test tools (not shipped)

Approved by the user on 2026-11-10 (roadmap-w1): **Playwright**, the browser driver that `apps/desktop/tests/smoke.mjs`
already expected (`require("playwright")`), as a devDependency of `apps/desktop`. Not bundled in the installer; the
Chromium headless shell it drives is downloaded per developer into `%LOCALAPPDATA%\ms-playwright` (`pnpm -C
apps/desktop exec playwright install chromium`, ≈ 123 MB).

| Package | Version | License | Why it is there |
|---|---|---|---|
| playwright (+ playwright-core) | 1.65.0 | Apache-2.0 | `tests/smoke.mjs`: opens every registered function on an isolated test instance |
