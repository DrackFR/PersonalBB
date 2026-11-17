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

/// CPython `math.fsum` (Shewchuk's exact partials, then the half-even fix across partials, as in mathmodule.c) for
/// finite items. `None` where Python raises or the result is not finite (a NaN / ±inf item, an intermediate
/// overflow): the caller declines and the Python reference answers.
pub(crate) fn py_fsum<I: IntoIterator<Item = f64>>(items: I) -> Option<f64> {
    let mut p: Vec<f64> = Vec::with_capacity(32);
    for mut x in items {
        if !x.is_finite() {
            return None;
        }
        let mut i = 0usize;
        for j in 0..p.len() {
            let mut y = p[j];
            if x.abs() < y.abs() {
                std::mem::swap(&mut x, &mut y);
            }
            let hi = x + y;
            let yr = hi - x;
            let lo = y - yr;
            if lo != 0.0 {
                p[i] = lo;
                i += 1;
            }
            x = hi;
        }
        p.truncate(i);
        if x != 0.0 {
            if !x.is_finite() {
                return None; // OverflowError("intermediate overflow in fsum")
            }
            p.push(x);
        }
    }
    let mut n = p.len();
    let mut hi = 0.0f64;
    if n > 0 {
        n -= 1;
        hi = p[n];
        let mut lo = 0.0f64;
        while n > 0 {
            let x = hi;
            n -= 1;
            let y = p[n];
            hi = x + y;
            let yr = hi - x;
            lo = y - yr;
            if lo != 0.0 {
                break;
            }
        }
        if n > 0 && ((lo < 0.0 && p[n - 1] < 0.0) || (lo > 0.0 && p[n - 1] > 0.0)) {
            let y = lo * 2.0;
            let x = hi + y;
            let yr = x - hi;
            if y == yr {
                hi = x;
            }
        }
    }
    Some(hi)
}

/// CPython 3.12 `float_pow(iv, iw)` for the cases a kernel can twin: `None` where Python raises (0 ** negative,
/// OverflowError) or returns a complex number (negative base, fractional exponent). Same special cases and C `pow`
/// as perfstats.rs `fpow`.
pub(crate) fn py_fpow(iv: f64, iw: f64) -> Option<f64> {
    let odd = |x: f64| x.abs() % 2.0 == 1.0;
    if iw == 0.0 {
        return Some(1.0);
    }
    if iv.is_nan() {
        return Some(iv);
    }
    if iw.is_nan() {
        return Some(if iv == 1.0 { 1.0 } else { iw });
    }
    if iw.is_infinite() {
        let a = iv.abs();
        return Some(if a == 1.0 {
            1.0
        } else if (iw > 0.0) == (a > 1.0) {
            iw.abs()
        } else {
            0.0
        });
    }
    if iv.is_infinite() {
        let o = odd(iw);
        return Some(if iw > 0.0 {
            if o { iv } else { iv.abs() }
        } else if o {
            0.0f64.copysign(iv)
        } else {
            0.0
        });
    }
    if iv == 0.0 {
        if iw < 0.0 {
            return None;
        }
        return Some(if odd(iw) { iv } else { 0.0 });
    }
    let mut base = iv;
    let mut negate = false;
    if base < 0.0 {
        if iw != iw.floor() {
            return None;
        }
        base = -base;
        negate = odd(iw);
    }
    if base == 1.0 {
        return Some(if negate { -1.0 } else { 1.0 });
    }
    let ix = base.powf(black_box(iw));
    if ix.is_infinite() {
        return None;
    }
    Some(if negate { -ix } else { ix })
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

    #[test]
    fn py_fsum_matches_cpython_examples() {
        // math.fsum results on CPython 3.12
        assert_eq!(py_fsum(std::iter::repeat(0.1).take(10)), Some(1.0));
        assert_eq!(py_fsum([1e-16, 1.0, 1e16]), Some(10000000000000002.0));
        assert_eq!(py_fsum([1e100, 1.0, -1e100, 1e-100, 1e50, -1.0, -1e50]), Some(1e-100));
        assert_eq!(py_fsum([2.0f64.powi(53), -0.5, -2.0f64.powi(-54)]), Some(9007199254740991.0));
        assert_eq!(py_fsum(std::iter::empty()), Some(0.0));
        assert_eq!(py_fsum([1.7e308, 1.7e308]), None); // OverflowError in Python
        assert_eq!(py_fsum([1.0, f64::NAN]), None);
    }
}
