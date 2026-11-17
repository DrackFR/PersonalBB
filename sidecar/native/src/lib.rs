//! `personalbb_worker._pbbnative`: optional Rust twins of the worker's hottest pure-Python loops.
//!
//! The Python code stays the reference and the fallback (`personalbb_worker/native.py` picks this module only when
//! it is built and its ABI_VERSION matches). Every kernel here is **bit-identical** to its Python twin, which the
//! parity tests (`sidecar/tests/test_native.py`) check with exact equality. That holds because:
//!   * Rust never reorders float arithmetic or fuses a·b+c into an FMA unless asked, so each expression below keeps
//!     the Python evaluation order (left to right, same parenthesisation);
//!   * `py_sum` reproduces CPython ≥ 3.12 `sum()` of floats (Neumaier compensation, same final correction);
//!   * `ln`, `exp` and `powf` call the same C runtime functions CPython's `math.log`, `math.exp` and `x ** 2` call
//!     (`black_box` keeps constants from being folded at compile time and `x ** 2` from becoming `x * x`);
//!   * Python's exceptions on the same inputs (ZeroDivisionError, `math.log` domain error) are raised here too.
//!
//! One file per worker module (`garch.rs` ↔ `garch.py`, …), each behind a Cargo feature of the same name (all on by
//! default; one can be built alone while working on it). `pyfloat.rs` holds the shared CPython float semantics,
//! `pyrand.rs` the twin of `random.Random`.
//!
//! Change a kernel only together with its Python twin (named on each function), then run the parity tests.

use pyo3::prelude::*;

mod pyfloat;
mod pyrand;

#[cfg(feature = "garch")]
mod garch;
#[cfg(feature = "regimes")]
mod regimes;
#[cfg(feature = "perfstats")]
mod perfstats;
#[cfg(feature = "techind")]
mod techind;
#[cfg(feature = "calendar_br")]
mod calendar_br;
#[cfg(feature = "bonds")]
mod bonds;
#[cfg(feature = "dcf")]
mod dcf;
#[cfg(feature = "dcfmc")]
mod dcfmc;
#[cfg(feature = "risk")]
mod risk;
#[cfg(feature = "backtest")]
mod backtest;
#[cfg(feature = "rulebt")]
mod rulebt;
#[cfg(feature = "overfit")]
mod overfit;
#[cfg(feature = "atlas")]
mod atlas;
#[cfg(feature = "factorbench")]
mod factorbench;

/// Bumped whenever a signature or a result changes; `native.py` refuses a build with another value.
const ABI_VERSION: u32 = 4;

#[pymodule]
mod _pbbnative {
    use pyo3::prelude::*;

    #[pymodule_init]
    fn init(m: &Bound<'_, PyModule>) -> PyResult<()> {
        m.add("ABI_VERSION", super::ABI_VERSION)?;
        m.add("__version__", env!("CARGO_PKG_VERSION"))?;
        super::pyrand::register(m)?;
        #[cfg(feature = "garch")]
        super::garch::register(m)?;
        #[cfg(feature = "regimes")]
        super::regimes::register(m)?;
        #[cfg(feature = "perfstats")]
        super::perfstats::register(m)?;
        #[cfg(feature = "techind")]
        super::techind::register(m)?;
        #[cfg(feature = "calendar_br")]
        super::calendar_br::register(m)?;
        #[cfg(feature = "bonds")]
        super::bonds::register(m)?;
        #[cfg(feature = "dcf")]
        super::dcf::register(m)?;
        #[cfg(feature = "dcfmc")]
        super::dcfmc::register(m)?;
        #[cfg(feature = "risk")]
        super::risk::register(m)?;
        #[cfg(feature = "backtest")]
        super::backtest::register(m)?;
        #[cfg(feature = "rulebt")]
        super::rulebt::register(m)?;
        #[cfg(feature = "overfit")]
        super::overfit::register(m)?;
        #[cfg(feature = "atlas")]
        super::atlas::register(m)?;
        #[cfg(feature = "factorbench")]
        super::factorbench::register(m)?;
        Ok(())
    }
}
