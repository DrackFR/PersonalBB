# Packs: optional third-party Python libraries

A **pack** is a named, pinned set of Python wheels the worker can use but does not need to boot. The worker itself
stays stdlib-only; a function that wants a library asks for the pack (`packs.require("analysis")`) and, when it is
missing, the UI shows an install card instead of the panel. Rule and approvals: `CLAUDE.md` §3, `docs/dependencies.md`.

| Pack | Libraries | Enables | Download / disk |
|---|---|---|---|
| `schema` | pydantic | strict validation of external data | 2.8 / 11 MB |
| `analysis` | numpy, pandas, scipy, statsmodels | REG, PAIR (Johansen/Granger), SDIAG | 72.8 / ≈ 310–330 MB |
| `plots` (needs `analysis`) | matplotlib | statistical charts rendered in the worker | 19.6 / 66 MB |
| `realtime` (needs `analysis`) | MetaTrader5 | ticks and bars from a separately installed MetaTrader 5 terminal on Windows | 48 / 153 kB |
| `bigdata` | DuckDB | analytical SQL over local data and Parquet | 16.1 / 47 MB |
| `pricing` | QuantLib | curves, market calendars and instrument pricing | 13.3 / 41 MB |
| `pdf` | pdfplumber | text, tables and layout from PDF documents | 22.4 / 48 MB |
| `optim` (needs `analysis`) | CVXPY, Clarabel, OSQP, SCS, HiGHS | constrained portfolio optimization | 14.9 / 59 MB |
| `panel` (needs `analysis`) | linearmodels | fixed- and random-effects panel regressions and clustered inference | 2.1 / 9 MB |
| `pbquant` (needs `analysis`) | JupyterLab, ipykernel, ipywidgets, plotly, Voilà | PBQuant Desktop: research notebooks, examples, projects and apps (`BQNT`, `BQAP`; [guide](pbquant.md)) | 67.6 / ≈ 273–285 MB |

Sizes are per pack and exclude prerequisites. Native wheels use either the CPython 3.13 tag or a compatible
Windows x64 ABI tag. See [dependencies](dependencies.md) for the wheel inventory.

## Where they live
- Installed app: `%LOCALAPPDATA%\PersonalBB\packs\cp313-win_amd64\<pack>\` (one pip `--target` folder per pack, with a
  `.pbb-pack.json` marker). Outside the install folder, so updating the app never removes them; outside `state`/`data`,
  so backups do not carry them. The packs target the installer's Python 3.13 (`cp313-win_amd64`).
- Dev profile (`dev.ps1`, test workers): `%LOCALAPPDATA%\PersonalBB-Dev\packs`. `PERSONALBB_PACKS_DIR` overrides; with a
  profile set the worker refuses a folder inside the real `%LOCALAPPDATA%\PersonalBB`.
- Wheels (offline source): installer folder `<app>\wheelhouse\` (135 wheels, 215.0 MiB, plus `THIRD-PARTY-LICENSES.txt`);
  source checkout `apps/desktop/src-tauri/wheelhouse/` (git-ignored, built by `scripts\build-wheelhouse.ps1`).
  `PERSONALBB_WHEELHOUSE` overrides.

## Install and remove
- **From the app:** SOURCES -> Packs (or the install card a function shows) -> Install. The default source is the
  bundled wheelhouse (no network). Nothing installs without the click.
- **From the setup window:** the option "Install PBQuant Desktop too" installs `analysis` (if missing) and `pbquant`
  right after the application, with the app's own Python and the same CLI (`docs/updates.md`, Setup window).
- **PyPI fallback:** when the installer was built with `-NoPacks`, or the wheelhouse is incomplete, choose PyPI: a second
  confirmation names `pypi.org`; the wheels are still pinned and hash-checked against the lock.
- **`package.ps1 -NoPacks`:** no library is bundled, but the installer still ships `<app>\wheelhouse\` holding ONLY the
  hash-verified `pip` wheel of the lock (`# tool: pip`, about 2 MB) and its licence texts, because the embedded Python has
  no pip and the PyPI install runs pip from that wheel. `package.ps1` builds it with `build-wheelhouse.ps1 -PipOnly` in the
  separate staging folder `apps/desktop/src-tauri/wheelhouse-pip` (the full dev wheelhouse is not touched). In the app the
  packs then show the PyPI source only, after the second confirmation that names `pypi.org`.
- **Remove:** SOURCES -> Packs -> Remove. If a file is in use (a loaded DLL) removal finishes on the next worker start.
- **From a source checkout:**
  ```
  powershell -File scripts\dev.ps1 packs status
  powershell -File scripts\dev.ps1 packs install analysis            # -Source pypi if there is no wheelhouse
  powershell -File scripts\dev.ps1 packs remove analysis
  ```
  The script asks you to type `y` before installing or removing (that typing is the confirmation; the worker CLI gets
  `--yes` only then). Build the wheelhouse first for offline installs: `powershell -File scripts\build-wheelhouse.ps1`.
- **A source checkout on another Python** (for example 3.12) cannot use the 3.13 packs (`install_supported` is false).
  Install the libraries into that Python yourself (`pip install numpy pandas scipy statsmodels matplotlib pydantic`);
  `status` reports them as `system`. PBQuant Desktop then runs the JupyterLab of that Python
  (`pip install jupyterlab ipykernel ipywidgets plotly voila`).

## Tests with the packs
`python -m unittest discover -s sidecar/tests -t sidecar/tests` runs without packs (their tests skip). The local suite with
packs is `scripts/test_with_packs.py`, run with the embedded Python 3.13 (it installs into a throwaway folder, never the
real one). In CI the `packs` job installs from the lock into a temp folder and sets `PERSONALBB_TEST_PACKS_DIR` so the suite
uses it (`_isolation.py` otherwise pins a fresh empty packs dir).

## Troubleshooting
- **"needs <pack>" card keeps showing:** `GET /api/packs` (or `dev.ps1 packs status`) says why: `outdated` (installed version
  outside the manifest range: install again), `broken` (marker present but an import is missing: remove, then install),
  `error` (last job's message, with the log tail).
- **Install refused:** the Python is not 3.13 (see above), a required pack is missing (`plots`, `realtime`, `optim`
  and `panel` need `analysis`), another
  install is running, or the wheelhouse is incomplete (use PyPI or rebuild it).
- **Hash mismatch:** the wheel is not the one in `sidecar/packs/packs.lock`; do not work around it. Rebuild the wheelhouse
  (it removes and refetches wrong files); if PyPI itself changed a file, stop and report.
- **DLL load failure on import (Windows):** reinstall the pack; a half-removed folder is finished at the next worker start.
- **matplotlib slow on the first import:** it builds its font cache in `<packs>\cp313-win_amd64\_mplcache` once.
- **Disk space:** `analysis` needs about 310–330 MB (unpacked files plus the `.pyc` pip compiles); removing a pack frees it. When its libraries are loaded in the running worker (Windows keeps the DLLs open), the folder is renamed aside and deleted at the next start; SOURCES says so.
