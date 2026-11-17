"""Optional Rust kernels: personalbb_worker/_pbbnative (.pyd / .abi3.so), built from sidecar/native by
scripts/build-native.ps1 (PyO3, abi3: one build for Python >= 3.12).

What runs in Rust (each twin is bit-identical to its Python code, which stays the reference and the fallback):
  - garch: the GARCH(1,1) likelihood and the whole parameter search (GarchSeries), the variance filter, realised
    vol, histogram and the numeric core of analyse / vol_state;
  - regimes: the HMM start (features, k-means), Baum–Welch EM, Viterbi, input clipping and the analyse summary;
  - perfstats (summary, drawdowns, monthly, rolling), techind (every indicator), calendar_br (business-day counts
    over longer spans), bonds (float present value, yield bisection, day counts);
  - dcf (sensitivity grids, reverse-DCF solves), dcfmc (the Monte Carlo draws, with pyrand.rs = random.Random);
  - risk (covariance, Euler, VaR/ES cores), backtest (simulate, metrics, schedule), rulebt (indicators, HMM forward
    filter, simulate, Monte Carlo paths, walk-forward grid);
  - overfit (sample moments behind PSR / MinTRL / DSR, PBO by CSCV with the seeded split sample = random.sample),
    atlas (the joint OLS with Newey–West errors, twin of nefin.ols), factorbench (factor_stats: rank ICs, quantile
    portfolios, turnover, rank autocorrelation).
One Rust file per module in sidecar/native/src; sidecar/native/README.md lists what is routed and what stays in
Python (I/O, handlers, Decimal and statistics.* arithmetic, rounding, dict assembly). A kernel returns None for
input it cannot twin exactly (ints in a float series, NaN reaching a sort, …) and the Python code then answers.
The kernels release the GIL while they run, so other requests keep their share of the worker.

module() returns the extension or None: not built (source checkout, Linux CI), built for another ABI_VERSION (stale:
rebuild), failed to load, or switched off with PERSONALBB_NATIVE=0. Callers keep their Python path for None, so the
worker never depends on the build. status() says which case applies (shown in DIAG).
"""

import os
import threading
from contextlib import contextmanager

ABI_VERSION = 4  # must equal ABI_VERSION in sidecar/native/src/lib.rs

_lock = threading.Lock()
_loaded = False
_mod = None
_reason = "not loaded yet"
_off = 0  # python_only() depth


def _disabled_by_env() -> bool:
    return os.environ.get("PERSONALBB_NATIVE", "").strip().lower() in ("0", "off", "false", "no")


def _load() -> None:
    global _loaded, _mod, _reason
    with _lock:
        if _loaded:
            return
        try:
            from . import _pbbnative as m
        except ModuleNotFoundError:
            _reason = "not built (scripts/build-native.ps1)"
        except Exception as e:  # a broken build (e.g. "DLL load failed") must never stop the worker
            _reason = f"failed to load: {e.__class__.__name__}: {e}"
        else:
            got = getattr(m, "ABI_VERSION", None)
            if got != ABI_VERSION:
                _reason = f"stale build (ABI {got}, expected {ABI_VERSION}): run scripts/build-native.ps1"
            else:
                _mod, _reason = m, "ok"
        _loaded = True


def module():
    """The extension module, or None (see the module docstring)."""
    if _off or _disabled_by_env():
        return None
    if not _loaded:
        _load()
    return _mod


def status() -> dict:
    if not _loaded:
        _load()
    disabled = _disabled_by_env()
    reason = "switched off (PERSONALBB_NATIVE=0)" if disabled else _reason
    return {"available": _mod is not None and not disabled, "disabled": disabled, "reason": reason,
            "abi": ABI_VERSION, "version": getattr(_mod, "__version__", None),
            "file": getattr(_mod, "__file__", None),
            "kernels": sorted(n for n in dir(_mod) if not n.startswith("_") and n != "ABI_VERSION") if _mod else []}


@contextmanager
def python_only():
    """Run the pure-Python kernels inside the block (parity tests, benchmarks). Process-wide, not thread-local."""
    global _off
    _off += 1
    try:
        yield
    finally:
        _off -= 1
