//! Kernels of `personalbb_worker/bonds.py`: the float present value of the "simple" method (`_pv`), its
//! scenario batch, the bisection of `yield_from_price` and the incremental DU count `_dus`.
//!
//! The STN method stays in Python: it is `decimal.Decimal` arithmetic at 40 significant digits whose power with
//! a fractional exponent (`base ** expo`) is mpdecimal's exp/ln, not reproducible here without a big-number crate.
//! The truncation helpers (`trunc`, `dtrunc`, `dround`) are Decimal too and run once per price.
//!
//! A kernel returns `None` where Python would produce a complex number (a negative `1 + y` raised to a fractional
//! `du / 252`); the wrapper then runs the Python reference.

use std::hint::black_box;

use pyo3::exceptions::{PyOverflowError, PyZeroDivisionError};
use pyo3::prelude::*;

#[derive(Debug, Clone, Copy, PartialEq)]
enum Fail {
    ZeroDiv,
    ZeroPow,
    Overflow,
    Fallback,
}

type R<T> = Result<T, Fail>;

fn run<T>(r: R<T>) -> PyResult<Option<T>> {
    match r {
        Ok(v) => Ok(Some(v)),
        Err(Fail::Fallback) => Ok(None),
        Err(Fail::ZeroDiv) => Err(PyZeroDivisionError::new_err("float division by zero")),
        Err(Fail::ZeroPow) => Err(PyZeroDivisionError::new_err("0.0 cannot be raised to a negative power")),
        Err(Fail::Overflow) => Err(PyOverflowError::new_err((34, "Result too large"))),
    }
}

#[inline]
fn is_odd_int(x: f64) -> bool {
    x.abs() % 2.0 == 1.0
}

/// CPython 3.12 `float_pow` (see perfstats.rs for the notes; a copy so `bonds` builds without `perfstats`).
fn fpow(iv: f64, iw: f64) -> R<f64> {
    if iw == 0.0 {
        return Ok(1.0);
    }
    if iv.is_nan() {
        return Ok(iv);
    }
    if iw.is_nan() {
        return Ok(if iv == 1.0 { 1.0 } else { iw });
    }
    if iw.is_infinite() {
        let a = iv.abs();
        return Ok(if a == 1.0 {
            1.0
        } else if (iw > 0.0) == (a > 1.0) {
            iw.abs()
        } else {
            0.0
        });
    }
    if iv.is_infinite() {
        let odd = is_odd_int(iw);
        return Ok(if iw > 0.0 {
            if odd { iv } else { iv.abs() }
        } else if odd {
            0.0f64.copysign(iv)
        } else {
            0.0
        });
    }
    if iv == 0.0 {
        let odd = is_odd_int(iw);
        if iw < 0.0 {
            return Err(Fail::ZeroPow);
        }
        return Ok(if odd { iv } else { 0.0 });
    }
    let mut base = iv;
    let mut negate = false;
    if base < 0.0 {
        if iw != iw.floor() {
            return Err(Fail::Fallback);
        }
        base = -base;
        negate = is_odd_int(iw);
    }
    if base == 1.0 {
        return Ok(if negate { -1.0 } else { 1.0 });
    }
    let ix = base.powf(black_box(iw));
    if ix.is_infinite() {
        return Err(Fail::Overflow);
    }
    Ok(if negate { -ix } else { ix })
}

/// Twin of the arithmetic of `bonds._pv(flows, settle, y)`: (total, pv per flow). `disc = (1 + y) ** (du / 252)`,
/// `pv = cf / disc`, `total += pv` (a running sum, not `sum()`).
fn pv(cfs: &[f64], dus: &[i64], y: f64, pvs: Option<&mut Vec<f64>>) -> R<f64> {
    let mut total = 0.0f64;
    let base = 1.0 + y;
    let mut pvs = pvs;
    for (&cf, &du) in cfs.iter().zip(dus) {
        let disc = fpow(base, du as f64 / 252.0)?;
        if disc == 0.0 {
            return Err(Fail::ZeroDiv);
        }
        let p = cf / disc;
        total += p;
        if let Some(v) = pvs.as_deref_mut() {
            v.push(p);
        }
    }
    Ok(total)
}

/// bonds._pv(flows, settle, y) without the table: (total, [pv per flow]); `cfs` / `dus` are the flows' amounts and
/// `_dus(settle, dates)`. None = complex result in Python (fallback).
#[pyfunction]
fn bonds_pv(py: Python<'_>, cfs: Vec<f64>, dus: Vec<i64>, y: f64) -> PyResult<Option<(f64, Vec<f64>)>> {
    run(py.detach(|| {
        let mut pvs = Vec::with_capacity(cfs.len());
        pv(&cfs, &dus, y, Some(&mut pvs)).map(|t| (t, pvs))
    }))
}

/// [bonds._pv(flows, settle, y)[0] for y in ys], in order (price()'s rate scenarios). None = fallback.
#[pyfunction]
fn bonds_pv_totals(py: Python<'_>, cfs: Vec<f64>, dus: Vec<i64>, ys: Vec<f64>) -> PyResult<Option<Vec<f64>>> {
    run(py.detach(|| ys.iter().map(|&y| pv(&cfs, &dus, y, None)).collect::<R<Vec<f64>>>()))
}

/// Twin of `bonds._bisect(flows, settle, target, lo, hi, iters)`: `iters` halvings of [lo, hi] on
/// `_pv(...)[0] > target`, then the midpoint. None = fallback.
#[pyfunction]
fn bonds_bisect(py: Python<'_>, cfs: Vec<f64>, dus: Vec<i64>, target: f64, lo: f64, hi: f64, iters: u32)
                -> PyResult<Option<f64>> {
    run(py.detach(|| {
        let (mut lo, mut hi) = (lo, hi);
        for _ in 0..iters {
            let mid = (lo + hi) / 2.0;
            if pv(&cfs, &dus, mid, None)? > target {
                lo = mid;
            } else {
                hi = mid;
            }
        }
        Ok((lo + hi) / 2.0)
    }))
}

/// Twin of `bonds._dus(settle, dates)` on ordinals: DU from settle to each date, counted incrementally (a date
/// not after the previous one repeats the running count). Needs the `calendar_br` kernels.
#[cfg(feature = "calendar_br")]
#[pyfunction]
fn bonds_dus(py: Python<'_>, settle: i64, dates: Vec<i64>) -> PyResult<Vec<i64>> {
    use crate::calendar_br::{business_days_ord, MAX_ORD};
    if !(1..=MAX_ORD).contains(&settle) || dates.iter().any(|d| !(1..=MAX_ORD).contains(d)) {
        return Err(pyo3::exceptions::PyValueError::new_err("ordinal out of range"));
    }
    Ok(py.detach(|| {
        let (mut acc, mut prev) = (0i64, settle);
        dates
            .iter()
            .map(|&d| {
                if d > prev {
                    acc += business_days_ord(prev, d);
                    prev = d;
                }
                acc
            })
            .collect()
    }))
}

/// Adds this file's kernels to the extension module.
pub(crate) fn register(m: &Bound<'_, PyModule>) -> PyResult<()> {
    m.add_function(wrap_pyfunction!(bonds_pv, m)?)?;
    m.add_function(wrap_pyfunction!(bonds_pv_totals, m)?)?;
    m.add_function(wrap_pyfunction!(bonds_bisect, m)?)?;
    #[cfg(feature = "calendar_br")]
    m.add_function(wrap_pyfunction!(bonds_dus, m)?)?;
    Ok(())
}
