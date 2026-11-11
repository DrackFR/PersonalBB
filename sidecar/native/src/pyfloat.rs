//! CPython float semantics shared by every kernel (the crate docs in lib.rs say why they give bit-identical
//! results). Shared file: a kernel keeps module-specific helpers in its own file.
#![allow(dead_code)]

use std::hint::black_box;

use pyo3::exceptions::{PyValueError, PyZeroDivisionError};
use pyo3::prelude::*;

// ------------------------------------------------------------------ CPython float semantics

/// CPython ≥ 3.12 `sum()` over floats: the first item is added to the int 0 without compensation, the rest with
/// Neumaier's improved Kahan–Babuška step; the compensation is added at the end only when it is non-zero and finite.
#[inline]
pub(crate) fn py_sum<I: IntoIterator<Item = f64>>(items: I) -> f64 {
    let mut it = items.into_iter();
    let mut f = match it.next() {
        None => return 0.0,
        Some(x) => 0.0 + x,
    };
    let mut c = 0.0f64;
    for x in it {
        let t = f + x;
        if f.abs() >= x.abs() {
            c += (f - t) + x;
        } else {
            c += (x - t) + f;
        }
        f = t;
    }
    if c != 0.0 && c.is_finite() {
        f += c;
    }
    f
}

/// Python `max(a, b)` on floats: `b` only when `b > a` (so a NaN `a` is kept).
#[inline]
pub(crate) fn py_max(a: f64, b: f64) -> f64 {
    if b > a { b } else { a }
}

/// Python `x ** 2` on a float (CPython `float_pow`): 0.0 for a zero base, otherwise the C library's
/// `pow(|x|, 2.0)` (the sign is dropped by CPython itself for an even exponent).
#[inline]
pub(crate) fn py_pow2(x: f64) -> f64 {
    if x == 0.0 {
        return 0.0;
    }
    x.abs().powf(black_box(2.0))
}

/// Python `math.sqrt(x)`: ValueError for x < 0.
#[inline]
pub(crate) fn py_sqrt(x: f64) -> Result<f64, KernelError> {
    if x < 0.0 {
        return Err(KernelError::LogDomain);
    }
    Ok(x.sqrt())
}

/// Python `math.log(x)`: ValueError for x ≤ 0, NaN passes through.
#[inline]
pub(crate) fn py_log(x: f64) -> Result<f64, KernelError> {
    if x <= 0.0 {
        return Err(KernelError::LogDomain);
    }
    Ok(x.ln())
}

/// Python `a / b` on floats: ZeroDivisionError when b == 0.
#[inline]
pub(crate) fn py_div(a: f64, b: f64) -> Result<f64, KernelError> {
    if b == 0.0 {
        return Err(KernelError::ZeroDivision);
    }
    Ok(a / b)
}

#[derive(Debug)]
pub(crate) enum KernelError {
    ZeroDivision,
    /// `math.log` / `math.sqrt` outside their domain: Python's "math domain error".
    LogDomain,
    Shape(&'static str),
}

impl From<KernelError> for PyErr {
    fn from(e: KernelError) -> PyErr {
        match e {
            KernelError::ZeroDivision => PyZeroDivisionError::new_err("float division by zero"),
            KernelError::LogDomain => PyValueError::new_err("math domain error"),
            KernelError::Shape(msg) => PyValueError::new_err(msg),
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn py_sum_matches_cpython_examples() {
        // sum([0.1] * 10) == 1.0 on CPython >= 3.12 (compensated); a naive loop gives 0.9999999999999999
        assert_eq!(py_sum(std::iter::repeat(0.1).take(10)), 1.0);
        assert_eq!(py_sum([1e100, 1.0, -1e100]), 1.0);
        assert_eq!(py_sum(std::iter::empty()), 0.0);
        assert!(py_sum([f64::INFINITY, 1.0]).is_infinite());
    }
}
