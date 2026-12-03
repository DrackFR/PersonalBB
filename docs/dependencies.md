# Third-party dependencies of the worker

Required by `CLAUDE.md` §3: every dependency the worker ships is listed here with its license, after the user approved
it in a conversation. The Tauri shell's own crates (`apps/desktop/src-tauri/Cargo.lock`) and the UI's npm packages
(`pnpm-lock.yaml`) are pinned in their lock files and not repeated here.

## Python packages (packs)

Approved by the user on **2026-11-09** (decisions **D1** bundle the wheels in the installer, **D2** scipy and statsmodels
included, **D4** the charting library is matplotlib; `docs/openbb-implementation-plan.md` §1, rule in `CLAUDE.md` §3).
Libraries are **packs**: optional, installed per user into `%LOCALAPPDATA%\PersonalBB\packs`, imported lazily through
`packs.require("<pack>")`, never at worker boot (guide: `docs/packs.md`). The original pins came from the OB-0.1 spike
(`docs/packs-spike-ob01.md`). The target is `cp313-win_amd64` (the installer's embedded Python 3.13.17). Wheel MB /
unpacked MB are measured. **Why not stdlib:** the original libraries provide BLAS/LAPACK kernels, regression and
distribution tests, plotting and validation. Short formulas such as ADF and GARCH remain in the standard library code.

**Approval record.** On 2026-11-10 the user approved the resolved closure of pydantic, numpy, pandas, scipy, statsmodels
and matplotlib plus pip as the installer tool. On 2026-11-26 the user approved MetaTrader5, DuckDB, QuantLib, pdfplumber,
CVXPY and linearmodels with their required wheels. On 2026-12-02 the user approved jupyterlab, ipykernel,
ipywidgets, plotly and voila with their required wheels (the `pbquant` pack). Licences were checked against the target wheels' licence files.
`THIRD-PARTY-LICENSES.txt` collects those texts and the supplemental notices specified below.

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

**`realtime`** (requires `analysis`, 48 kB download and approximately 153 kB installed). The standard library provides
no protocol for retrieving ticks and bars from the MetaTrader 5 terminal.

| Distribution | Version | Licence | Wheel / unpacked MB | Why it is there |
|---|---|---|---|---|
| MetaTrader5 | 5.0.6231 | MIT | 0.048 / 0.135 | Windows client bindings, requiring `numpy>=1.7` from `analysis` |

The Windows wheel contains MetaQuotes' MIT licence that permits redistribution with its notice. The MetaTrader 5
terminal is installed separately by the user. [MetaQuotes wheel](https://pypi.org/project/MetaTrader5/5.0.6231/).

**`bigdata`** (16.1 MB download and approximately 47 MB installed). The standard library has no columnar SQL engine
that can query Parquet directly.

| Distribution | Version | Licence | Wheel / unpacked MB | Why it is there |
|---|---|---|---|---|
| duckdb | 2.0.1 | MIT | 16.139 / 46.331 | embedded analytical SQL and Parquet reads, Windows x64 stable ABI |

The wheel includes the Apache-2.0 notices for its Spark interface. The supplemental notices include the native
source tree's vendored components, including Mbed TLS under its Apache-2.0 option. [DuckDB wheel](https://pypi.org/project/duckdb/2.0.1/).

**`pricing`** (13.3 MB download and approximately 41 MB installed). The standard library has no term structures,
market calendars or calibrated pricing engines.

| Distribution | Version | Licence | Wheel / unpacked MB | Why it is there |
|---|---|---|---|---|
| QuantLib | 1.44 | BSD-3-Clause | 13.291 / 39.005 | official Python bindings, Windows x64 stable ABI |

The wheel ships the QuantLib licence under `.data/data/share/doc/quantlib/LICENSE.TXT`. [QuantLib wheel](https://pypi.org/project/QuantLib/1.44/).

**`pdf`** (22.4 MB download and approximately 48 MB installed). The standard library cannot parse PDF text,
reconstruct table geometry or render pages.

| Distribution | Version | Licence | Wheel / unpacked MB | Why it is there |
|---|---|---|---|---|
| pdfplumber | 0.11.11 | MIT | 0.060 / 0.196 | position-aware text and table extraction |
| pdfminer.six | 20260107 | MIT | 6.592 / 8.553 | PDF parsing and text layout |
| pypdfium2 | 5.15.2 | Apache-2.0 OR BSD-3-Clause, with PDFium BSD-3-Clause and bundled notices | 4.188 / 8.488 | Windows rendering through bundled PDFium |
| pillow | 13.0.0 | MIT-CMU | 7.285 / 14.882 | image processing, same pin as `plots` |
| charset-normalizer | 3.5.3 | MIT | 0.214 / 0.580 | charset decoding for pdfminer.six |
| cryptography | 50.0.2 | Apache-2.0 OR BSD-3-Clause | 3.825 / 10.463 | encrypted PDF support in pdfminer.six, statically linked OpenSSL 4.0.3 (Apache-2.0) |
| cffi | 2.1.1 | MIT-0, with libffi under MIT | 0.186 / 0.567 | C interface for cryptography, same pin as `optim` |
| pycparser | 3.12 | BSD-3-Clause | 0.063 / 0.262 | C declaration parsing for cffi, same pin as `optim` |

The PDFium notices include FreeType under the permissive FreeType License and separate notices for other
platforms, such as the GCC runtimes from the Linux musl build. Pillow's XZ component is `liblzma` (0BSD).
[pdfplumber wheel](https://pypi.org/project/pdfplumber/0.11.11/), [PDFium licensing](https://pypdfium2.readthedocs.io/en/stable/readme.html#licensing).

**`optim`** (requires `analysis`, 14.9 MB download and approximately 59 MB installed). The standard library has no
convex modeling and solver stack for constrained portfolio optimization.

| Distribution | Version | Licence | Wheel / unpacked MB | Why it is there |
|---|---|---|---|---|
| cvxpy | 1.8.2 | Apache-2.0 | 1.297 / 4.371 | convex modeling, with numpy and scipy from `analysis` |
| clarabel | 0.11.1 | Apache-2.0 | 0.887 / 2.226 | conic solver |
| osqp | 1.1.3 | Apache-2.0 | 0.317 / 0.897 | quadratic solver |
| scs | 3.3.1 | MIT, with supplemental notices | 7.632 / 28.735 | conic solver, bundles OpenBLAS 0.3.33 on Windows |
| highspy | 1.16.0 | MIT | 3.118 / 9.171 | HiGHS linear and mixed-integer solver, with native notices in the wheel |
| cffi | 2.1.1 | MIT-0, with libffi under MIT | 0.186 / 0.567 | C interface for Clarabel, same pin as `pdf` |
| pycparser | 3.12 | BSD-3-Clause | 0.063 / 0.262 | cffi, same pin as `pdf` |
| jinja2 | 3.1.6 | BSD-3-Clause | 0.135 / 0.497 | OSQP code generation |
| markupsafe | 3.0.4 | BSD-3-Clause | 0.014 / 0.036 | Jinja2 |
| setuptools | 84.2.1 | MIT | 0.876 / 3.003 | OSQP runtime dependency, includes its vendored notices |
| joblib | 1.6.0 | BSD-3-Clause | 0.306 / 0.922 | OSQP |
| cloudpickle | 3.1.3 | BSD-3-Clause | 0.022 / 0.069 | joblib serialization |

CVXPY 1.8.2 provides all four default solvers before the additional differentiation dependencies of the 1.9 line.
SCS 3.3.1 uses the conda-forge OpenBLAS build with LLVM Flang, whose notices ship alongside the BSD and Apache notices
for BLAS/LAPACK, AMD and QDLDL. [CVXPY wheel](https://pypi.org/project/cvxpy/1.8.2/), [SCS Windows build](https://github.com/bodono/scs-python/blob/3.3.1/.github/workflows/build.yml).

**`panel`** (requires `analysis`, 2.1 MB download and approximately 9 MB installed). The standard library does not
implement fixed- and random-effects panel regressions or clustered covariance estimators.

| Distribution | Version | Licence | Wheel / unpacked MB | Why it is there |
|---|---|---|---|---|
| linearmodels | 7.1 | NCSA | 2.082 / 5.702 | panel estimators, reuses numpy, pandas, scipy, statsmodels, formulaic and packaging from `analysis` |
| mypy-extensions | 1.2.0 | MIT | 0.005 / 0.012 | typing primitives used by linearmodels |
| pyhdfe | 0.2.1 | MIT | 0.020 / 0.068 | absorption of high-dimensional fixed effects |

[linearmodels wheel](https://pypi.org/project/linearmodels/7.1/).

**`pbquant`** (requires `analysis`, 67.6 MB download and approximately 273 MB installed, 92 wheels): PBQuant Desktop,
the research environment behind `BQNT` / `BQAP` (`docs/pbquant.md`). Approved by the user on **2026-12-02**: jupyterlab,
ipykernel, ipywidgets, plotly and voila with their locked closure, bundled in the installer; the setup window asks
whether to install it. **Why not stdlib:** a notebook IDE, the Jupyter kernel protocol, interactive widgets and
interactive charts cannot be rewritten at a reasonable cost, and using the real JupyterLab keeps notebooks portable.
The libraries run only in the Jupyter server and its kernels (child processes started by `pbquant.py` through
`pbq/boot.py`), never in the worker. numpy, pandas, packaging, narwhals, python-dateutil, tzdata and typing-extensions
come from `analysis`.

| Distribution | Version | Licence | Wheel / unpacked MB | Why it is there |
|---|---|---|---|---|
| jupyterlab | 4.6.6 | BSD License | 17.335 / 41.960 | the notebook IDE itself (file browser, notebook editor, kernels, debugger UI) |
| ipykernel | 7.4.0 | BSD-3-Clause | 0.123 / 0.377 | the Python kernel that runs the notebook's code |
| ipywidgets | 8.1.9 | BSD 3-Clause License | 0.140 / 0.410 | interactive controls in notebooks and apps (inputs, buttons, tabs) |
| plotly | 7.2.0 | MIT | 9.703 / 40.444 | interactive charts (heatmaps, time series) in notebooks and apps |
| voila | 0.5.13 | BSD License | 4.564 / 12.929 | renders a published notebook as an app (code hidden, widgets live) |
| anyio | 4.16.0 | MIT | 0.135 / 0.553 | transitive: httpx, jupyter-server |
| argon2-cffi | 25.1.0 | MIT | 0.015 / 0.035 | transitive: jupyter-server |
| argon2-cffi-bindings | 26.2.0 | MIT | 0.026 / 0.053 | transitive: argon2-cffi |
| arrow | 1.4.0 | Apache Software License | 0.069 / 0.306 | transitive: isoduration |
| asttokens | 3.0.2 | Apache 2.0 | 0.029 / 0.081 | transitive: stack-data |
| async-lru | 2.4.0 | MIT License | 0.010 / 0.028 | transitive: jupyterlab |
| attrs | 26.1.0 | MIT | 0.068 / 0.234 | transitive: jsonschema, referencing |
| babel | 2.19.0 | BSD-3-Clause | 10.984 / 33.496 | translations of JupyterLab's UI |
| beautifulsoup4 | 4.15.0 | MIT License | 0.110 / 0.406 | transitive: nbconvert |
| bleach | 6.4.0 | Apache Software License | 0.165 / 0.665 | transitive: nbconvert |
| certifi | 2026.11.20 | MPL-2.0 | 0.128 / 0.232 | CA bundle for requests/httpx (MPL-2.0, shipped unmodified) |
| cffi | 2.1.1 | MIT-0 | 0.186 / 0.567 | C interface for argon2-cffi-bindings, same pin as `pdf` and `optim` |
| charset-normalizer | 3.5.3 | MIT | 0.214 / 0.580 | requests, same pin as `pdf` |
| colorama | 0.4.6 | BSD License | 0.025 / 0.078 | transitive: ipython |
| comm | 0.2.3 | BSD License | 0.007 / 0.018 | transitive: ipykernel, ipywidgets |
| debugpy | 1.8.22 | MIT | 5.400 / 27.980 | notebook debugger backend of ipykernel |
| defusedxml | 0.7.1 | PSFL | 0.026 / 0.069 | transitive: nbconvert |
| executing | 2.3.0 | MIT | 0.029 / 0.099 | transitive: stack-data |
| fastjsonschema | 2.22.3 | BSD-3-Clause | 0.028 / 0.097 | transitive: nbformat |
| fqdn | 1.6.0 | MPL-2.0 | 0.013 / 0.033 | jsonschema format validator pulled by jupyter-events (MPL-2.0, shipped unmodified) |
| h11 | 0.16.0 | MIT | 0.038 / 0.104 | transitive: httpcore |
| httpcore | 1.0.9 | BSD-3-Clause | 0.079 / 0.288 | transitive: httpx |
| httpx | 0.29.0 | BSD-3-Clause | 0.074 / 0.295 | transitive: jupyterlab |
| idna | 3.20 | BSD-3-Clause | 0.070 / 0.342 | transitive: anyio, httpx, requests |
| ipython | 9.19.1 | BSD-3-Clause | 0.650 / 2.084 | transitive: ipykernel, ipywidgets |
| ipython-pygments-lexers | 1.1.1 | BSD License | 0.008 / 0.023 | transitive: ipython |
| isoduration | 20.11.0 | ISC License (ISCL) | 0.011 / 0.024 | transitive: jsonschema format validators (jupyter-events) |
| jedi | 0.20.1 | MIT | 4.886 / 14.584 | code completion in the kernel |
| jinja2 | 3.1.6 | BSD-3-Clause | 0.135 / 0.497 | page templates of Jupyter Server and nbconvert, same pin as `optim` |
| json5 | 0.17.3 | Apache-2.0 | 0.035 / 0.126 | transitive: jupyterlab-server |
| jsonpointer | 3.12 | BSD-3-Clause | 0.011 / 0.026 | transitive: jsonschema format validators (jupyter-events) |
| jsonschema | 4.26.0 | MIT | 0.091 / 0.476 | transitive: jupyter-events, jupyterlab-server, nbformat |
| jsonschema-specifications | 2025.9.1 | MIT | 0.018 / 0.047 | transitive: jsonschema |
| jupyter-builder | 1.3.1 | Apache-2.0 AND BSD-2-Clause AND BSD-3-Clause AND ISC AND MIT | 0.951 / 2.753 | transitive: jupyterlab |
| jupyter-client | 8.10.0 | BSD License | 0.110 / 0.362 | transitive: ipykernel, jupyter-server, nbclient |
| jupyter-core | 5.9.1 | BSD-3-Clause | 0.029 / 0.090 | transitive: ipykernel, jupyter-builder, jupyter-client |
| jupyter-events | 0.12.1 | BSD License | 0.020 / 0.047 | transitive: jupyter-server |
| jupyter-lsp | 2.3.1 | BSD-3-Clause | 0.078 / 0.254 | transitive: jupyterlab |
| jupyter-server | 2.21.1 | BSD License | 0.395 / 1.724 | the HTTP/WebSocket server JupyterLab and Voilà run on |
| jupyter-server-terminals | 0.5.4 | BSD License | 0.014 / 0.031 | transitive: jupyter-server |
| jupyterlab-pygments | 0.3.0 | BSD License | 0.016 / 0.038 | transitive: nbconvert |
| jupyterlab-server | 2.28.1 | BSD License | 0.060 / 0.189 | transitive: jupyterlab, voila |
| jupyterlab-widgets | 3.0.17 | BSD License | 0.217 / 0.732 | ipywidgets' JupyterLab extension (prebuilt) |
| lark | 1.3.1 | MIT | 0.113 / 0.358 | transitive: rfc3987-syntax |
| markupsafe | 3.0.4 | BSD-3-Clause | 0.014 / 0.036 | Jinja2, same pin as `optim` |
| matplotlib-inline | 0.2.2 | BSD-3-Clause | 0.010 / 0.021 | transitive: ipykernel, ipython |
| mistune | 3.4.0 | BSD-3-Clause | 0.070 / 0.213 | transitive: nbconvert |
| nbclient | 0.11.0 | BSD License | 0.025 / 0.081 | transitive: nbconvert, voila |
| nbconvert | 7.17.2 | BSD License | 0.262 / 0.948 | transitive: jupyter-server, voila |
| nbformat | 5.11.1 | BSD License | 0.080 / 0.290 | transitive: jupyter-server, nbclient, nbconvert |
| nest-asyncio2 | 1.7.4 | BSD | 0.009 / 0.024 | transitive: ipykernel |
| notebook-shim | 0.2.4 | BSD License | 0.013 / 0.035 | transitive: jupyterlab |
| pandocfilters | 1.5.1 | BSD-3-Clause | 0.009 / 0.020 | transitive: nbconvert |
| parso | 0.8.7 | MIT | 0.107 / 0.355 | transitive: jedi |
| platformdirs | 4.14.9 | MIT | 0.094 / 0.686 | transitive: jupyter-core |
| prometheus-client | 0.26.0 | Apache-2.0 AND BSD-2-Clause | 0.064 / 0.213 | transitive: jupyter-server |
| prompt-toolkit | 3.0.53 | BSD License | 0.392 / 1.398 | transitive: ipython |
| psutil | 7.2.2 | BSD-3-Clause | 0.138 / 0.451 | transitive: ipython |
| pure-eval | 0.2.4 | MIT | 0.012 / 0.033 | transitive: stack-data |
| pycparser | 3.12 | BSD-3-Clause | 0.063 / 0.262 | cffi, same pin as `pdf` and `optim` |
| pygments | 2.21.0 | BSD-2-Clause | 1.250 / 4.621 | transitive: ipython, ipython-pygments-lexers, nbconvert |
| python-json-logger | 4.2.0 | BSD-2-Clause | 0.015 / 0.040 | transitive: jupyter-events |
| pywinpty | 3.1.2 | MIT License | 2.107 / 6.982 | Windows pseudo-terminal for Jupyter's terminals (disabled in our server config, still a hard requirement) |
| pyyaml | 6.0.4 | MIT | 0.154 / 0.477 | transitive: jupyter-events |
| pyzmq | 27.3.0 | BSD-3-Clause | 0.642 / 1.536 | kernel messaging (bundles libzmq, MPL-2.0, and libsodium, ISC) |
| referencing | 0.37.0 | MIT | 0.027 / 0.115 | transitive: jsonschema, jsonschema-specifications, jupyter-events |
| requests | 2.34.2 | Apache-2.0 | 0.073 / 0.234 | transitive: jupyterlab-server |
| rfc3339-validator | 0.1.4 | MIT license | 0.003 / 0.005 | transitive: jupyter-events |
| rfc3986-validator | 0.1.1 | MIT license | 0.004 / 0.008 | transitive: jupyter-events |
| rfc3987-syntax | 1.1.0 | MIT | 0.008 / 0.018 | transitive: jsonschema format validators (jupyter-events) |
| rpds-py | 2026.9.1 | MIT | 0.222 / 0.588 | transitive: jsonschema, referencing |
| send2trash | 2.2.0 | BSD-3-Clause | 0.017 / 0.034 | transitive: jupyter-server |
| six | 1.17.0 | MIT | 0.011 / 0.038 | transitive: rfc3339-validator |
| soupsieve | 4.1.4 | MIT | 0.062 / 0.228 | transitive: beautifulsoup4 |
| stack-data | 0.6.3 | MIT | 0.025 / 0.075 | transitive: ipython |
| terminado | 0.18.1 | BSD License | 0.014 / 0.033 | transitive: jupyter-server, jupyter-server-terminals |
| tinycss2 | 1.5.1 | BSD License | 0.028 / 0.109 | transitive: jsonschema format validators (jupyter-events) |
| tornado | 6.6.1 | Apache-2.0 | 0.536 / 2.066 | web server and event loop of Jupyter Server |
| traitlets | 5.16.1 | BSD License | 0.086 / 0.320 | transitive: ipykernel, ipython, ipywidgets |
| uri-template | 1.3.0 | MIT License | 0.011 / 0.038 | transitive: jsonschema format validators (jupyter-events) |
| urllib3 | 2.8.0 | MIT | 0.136 / 0.450 | transitive: requests |
| wcwidth | 0.9.5 | MIT License | 0.620 / 3.127 | transitive: prompt-toolkit |
| webcolors | 25.10.0 | BSD-3-Clause | 0.015 / 0.045 | transitive: jsonschema format validators (jupyter-events) |
| webencodings | 0.6.1 | BSD License | 0.009 / 0.028 | transitive: bleach, tinycss2 |
| websocket-client | 1.9.2 | Apache-2.0 | 0.096 / 0.363 | transitive: jupyter-server |
| websockets | 17.4 | BSD-3-Clause | 0.220 / 0.831 | transitive: voila |
| widgetsnbextension | 4.0.16 | BSD 3-Clause License | 2.225 / 9.242 | ipywidgets' front-end files |

Every wheel carries its own licence files (collected in `THIRD-PARTY-LICENSES.txt`). All are permissive (MIT, BSD,
Apache-2.0, ISC, PSF) except `certifi` and `fqdn`, which are MPL-2.0 and are redistributed unmodified with their licence
text; `pyzmq` (BSD-3-Clause) bundles libzmq (MPL-2.0) and libsodium (ISC), whose texts are in the wheel. JupyterLab's
front-end bundle ships its own `third-party-licenses.json` inside the wheel. The server is configured not to call home:
no news feed, no update check, extension manager read-only (`pbquant.lab_config`).
[JupyterLab wheel](https://pypi.org/project/jupyterlab/4.6.6/), [Voilà wheel](https://pypi.org/project/voila/0.5.13/).

**Installer tool** (lock section `# tool: pip`, not a pack, never installed into a packs folder):

| Distribution | Version | Licence | Wheel / unpacked MB | Why it is there |
|---|---|---|---|---|
| pip | 26.3 | MIT (its vendored libraries are MIT, BSD, Apache-2.0, ISC, PSF; licence files are in `THIRD-PARTY-LICENSES.txt`) | 2.0 / 6.2 | the embedded Python has no pip; the installer runs it from its wheel (`python -I pip-26.3-py3-none-any.whl/pip install ...`) |

With `package.ps1 -NoPacks` the wheelhouse shipped is only this wheel (+ its licence texts), staged by
`build-wheelhouse.ps1 -PipOnly` in `apps/desktop/src-tauri/wheelhouse-pip`; the PyPI fallback needs it.

**Distribution check.** The wheelhouse has 135 distinct wheels including pip. It deduplicates the shared pins for
typing-extensions (`schema` and `analysis`), Pillow (`plots` and `pdf`), cffi and pycparser (`pdf`, `optim` and
`pbquant`), jinja2 and markupsafe (`optim` and `pbquant`) and charset-normalizer (`pdf` and `pbquant`).

**Microsoft runtime DLLs.** The numpy, pandas and highspy wheels contain `msvcp140-*.dll` (Visual C++ runtime) under
their `*.libs/` folders. The installer redistributes them as shipped under Microsoft's Visual C++ runtime
redistribution terms. `THIRD-PARTY-LICENSES.txt` names the files found in each wheel. numpy also bundles OpenBLAS
(BSD-3-Clause) and its licence texts; matplotlib bundles the DejaVu and STIX fonts (`LICENSE_DEJAVU`, `LICENSE_STIX`),
and scipy bundles further libraries (`LICENSE_DOP` and the list in its licence file); all of these texts are included.

The wheel files total 225.5 MB (215.0 MiB) with the `pbquant` pack, up 67.0 MB (63.9 MiB) from 158.5 MB (151.1 MiB).
Adding the wheel delta to the previous installer estimate (about 169 MiB) gives about 233 MiB, above the 150 MiB
warning in `package.ps1`; the user accepted the bundled size on 2026-12-02. The exact size depends on NSIS
compression.

### How the lock, the wheelhouse and the checks work
- `sidecar/packs/packs.json` is the manifest (packs, import names with version ranges, sizes, licences);
  `sidecar/packs/packs.lock` is generated by `scripts/lock_packs.py` (pip requirements format, exact `==` version and one
  SHA-256 per wheel for `cp313-win_amd64`, cross-checked with PyPI's JSON API). Never edit the lock by hand. A library
  that is not in the lock does not ship.
- `scripts/build-wheelhouse.ps1` downloads exactly the lock's wheels from PyPI (`--require-hashes --only-binary=:all:
  --no-deps`, explicit `--index-url https://pypi.org/simple`, `--isolated`) into the git-ignored
  `apps/desktop/src-tauri/wheelhouse/`, then verifies the folder: no extra file, every SHA-256 equal to the lock. It
  writes `THIRD-PARTY-LICENSES.txt` (every wheel's `.dist-info` licence files plus any `LICENSE*`/`LICENCE*`/`COPYING*`/`NOTICE*`
  file inside the wheel, identical wheel texts printed once, and the list of bundled Microsoft runtime DLLs) into the
  same folder. It appends any supplemental native-component notices in `sidecar/packs/notices/<wheel-basename>.txt`.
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
2. Update any supplemental notice tied to the old wheel, then run `powershell -File scripts/build-wheelhouse.ps1`.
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
| flag-icons (github.com/lipis/flag-icons), 4×3 set | 7.6.0 (npm, published 2026-10-15) | MIT (`LICENSE` copied next to the files) | `apps/desktop/public/flags/<cc>.svg` | 52 SVGs, 231,511 bytes (+ LICENSE 1,087 bytes) | `design/marks.ts` `flag()`: CAL (ecocal.ts) rows, Browse tree and typeahead, ECFC / ECST / WMA country lists, CROSS matrix / fixings / converter, WEI index names, CENB section heads |

- **Tarball:** `flag-icons-7.6.0.tgz` from `npm pack flag-icons@7.6.0 --ignore-scripts` (registry
  `https://registry.npmjs.org/flag-icons/-/flag-icons-7.6.0.tgz`), SHA-256
  `99d6feb80562dcaa83700ef184094d7c7b6587cc216b3fab1546cb1643e611a9` (SHA-1 `79668a719f1ca591002ddda20dbe7e364bb96621`, equal
  to the registry's `dist.shasum`). Files taken from `package/flags/4x3/`, byte for byte; none contains script, event
  handlers or external references (checked).
- **Codes (52):** ae ar at au be br ca ch cl cn co cz de dk eg es eu fi fr gb gr hk hu id ie il in is it jp kr kw mx my nl no nz
  ph pl pt ro ru sa se sg sk th tr tw us vn za (at be fi gr ie pt ru sk vn kw sa ae eg added 2026-12-03 from the same tarball for the
  CAL region tree: rest of the euro area, RU, VN, Gulf / Egypt) — the union of the economic-calendar countries (`tradingview_calendar.COUNTRIES`, BR/US official rows,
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

**World country shapes** for SPLC's MAP view, approved by the user on **2026-11-29** (BACKLOG SPLC): Natural Earth
1:110m Admin 0 countries, **public domain** (naturalearthdata.com). Not a package: `scripts/build_world_geo.py` (stdlib,
`python -I`) turns the GeoJSON into `apps/desktop/src/functions/splc-world.json` (176 countries, ISO-2 code, name and
rings in tenths of a degree, Antarctica dropped; 92,515 bytes), a Vite asset fetched the first time MAP opens (not in the
boot JS). Source: `https://raw.githubusercontent.com/nvkelso/natural-earth-vector/master/geojson/ne_110m_admin_0_countries.geojson`,
SHA-256 `6866c877d39cba9c357620878839b336d569f8c662d3cfab4cb1dbe2d39c977f` (838,726 bytes, 2026-11-29). Updating: download
into an empty folder, run the script, update the hash and size here.

## UI npm packages (bundled by Vite)

| Package | Version | Licence | Approved | Why it is there |
|---|---|---|---|---|
| three | 0.187.0 (`^0.187.0`, pnpm-lock integrity `sha512-Qiu7R+Cm…Y8etA==`) | MIT | user, 2026-11-29 (BACKLOG SPLC-3) | SPLC's 3D views (NETWORK, SECTORS): WebGL scene, spheres, lines, ray picking. Imported only by `functions/splc-3d.ts`, which `splc.ts` loads with `import()` the first time a 3D tab opens: its own chunk (≈ 526 KB minified), never in the boot JS. No type package: `src/three-shim.d.ts` types its imports `any` (`@types/three` was not added) |

## Dev/test tools (not shipped)

Approved by the user on 2026-11-10 (roadmap-w1): **Playwright**, the browser driver that `apps/desktop/tests/smoke.mjs`
already expected (`require("playwright")`), as a devDependency of `apps/desktop`. Not bundled in the installer; the
Chromium headless shell it drives is downloaded per developer into `%LOCALAPPDATA%\ms-playwright` (`pnpm -C
apps/desktop exec playwright install chromium`, ≈ 123 MB).

| Package | Version | License | Why it is there |
|---|---|---|---|
| playwright (+ playwright-core) | 1.65.0 | Apache-2.0 | `tests/smoke.mjs`: opens every registered function on an isolated test instance |

Approved by the user on **2026-12-03** ("I approve pytest and anything necessary"): the Python test runner. Installed
per developer into the Python that runs the tests, from `scripts/requirements-dev.txt` (pinned, `--require-hashes`,
wheels only, PyPI only); never imported by the worker, never in the installer or a pack. Use: `docs/testing.md`.
**Why not stdlib:** `unittest` runs on one core (≈ 11 min for the suite); xdist runs it on every core (≈ 1.5 min), and
testmon re-runs only the tests an edit affects.

| Package | Version | License | Why it is there |
|---|---|---|---|
| pytest | 9.2.0 | MIT | runs the unittest suite (`sidecar/pytest.ini`, `sidecar/tests/conftest.py`) |
| pytest-xdist | 3.8.0 | MIT | one test process per core (`wt.ps1 verify` / `test`) |
| pytest-testmon | 2.4.1 | MIT | `wt.ps1 test`: only the tests affected by the edits since the last run |
| coverage | 7.18.0 | Apache-2.0 | pytest-testmon's line tracing |
| execnet | 2.1.2 | MIT | pytest-xdist's process channel |
| pluggy | 1.7.0 | MIT | pytest |
| iniconfig | 2.3.1 | MIT | pytest |
| packaging | 26.4 | Apache-2.0 OR BSD-2-Clause | pytest |
| pygments | 2.21.0 | BSD-2-Clause | pytest |
| colorama | 0.4.6 | BSD-3-Clause | pytest (Windows console colours) |
