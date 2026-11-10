# Third-party dependencies of the worker

Required by `CLAUDE.md` §3: every dependency the worker ships is listed here with its license, after the user approved
it in a conversation. The Tauri shell's own crates (`apps/desktop/src-tauri/Cargo.lock`) and the UI's npm packages
(`pnpm-lock.yaml`) are pinned in their lock files and not repeated here.

## Python packages (packs)

None yet. The worker is stdlib-only until Phase 0 of `docs/openbb-implementation-plan.md` (`packs.py`) lands.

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

## Dev/test tools (not shipped)

Approved by the user on 2026-11-10 (roadmap-w1): **Playwright**, the browser driver that `apps/desktop/tests/smoke.mjs`
already expected (`require("playwright")`), as a devDependency of `apps/desktop`. Not bundled in the installer; the
Chromium headless shell it drives is downloaded per developer into `%LOCALAPPDATA%\ms-playwright` (`pnpm -C
apps/desktop exec playwright install chromium`, ≈ 123 MB).

| Package | Version | License | Why it is there |
|---|---|---|---|
| playwright (+ playwright-core) | 1.65.0 | Apache-2.0 | `tests/smoke.mjs`: opens every registered function on an isolated test instance |
