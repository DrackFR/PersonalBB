//! Kernels of `personalbb_worker/rulebt.py` (RBT rule back-tests).
//!
//! Each `#[pyfunction]` names its Python twin; `sidecar/tests/test_native_rulebt.py` checks they agree exactly.
//! Kernels read their arguments as Python objects and return None when an item is not of the exact type the twin is
//! written for (a list item that is an int, a bool or a subclass where a float is expected, an int parameter given as
//! a float…), or when a NaN / ±inf would reach a sort, whose order Python's timsort decides for inconsistent keys: the
//! caller then runs the Python reference, so types, results and errors stay Python's. Python's exceptions on the
//! inputs a kernel does accept (ZeroDivisionError, math domain / range errors, IndexError, OverflowError of `x ** y`)
//! are raised at the same point of the computation.

use std::hint::black_box;

use pyo3::exceptions::{PyIndexError, PyOverflowError, PyTypeError, PyValueError};
use pyo3::prelude::*;
use pyo3::types::{PyBool, PyFloat, PyInt, PyList, PyString, PyTuple};

use crate::pyfloat::{py_div, py_log, py_max, py_sqrt, py_sum, KernelError};
use crate::pyrand::PyRandom;

const ANN: f64 = 252.0;

// ------------------------------------------------------------------ errors

#[derive(Debug)]
enum Fail {
    Kernel(KernelError),
    /// CPython `float_pow` with ERANGE: OverflowError(34, 'Result too large').
    PowRange,
    /// `math.exp` overflow.
    ExpRange,
    Index,
    /// `None - float` in the GARCH filter.
    NoneOperand,
    Value(&'static str),
    Overflow(&'static str),
}

type R<T> = Result<T, Fail>;

impl From<KernelError> for Fail {
    fn from(e: KernelError) -> Self {
        Fail::Kernel(e)
    }
}

impl From<Fail> for PyErr {
    fn from(e: Fail) -> PyErr {
        match e {
            Fail::Kernel(k) => k.into(),
            Fail::PowRange => PyOverflowError::new_err((34, "Result too large")),
            Fail::ExpRange => PyOverflowError::new_err("math range error"),
            Fail::Index => PyIndexError::new_err("list index out of range"),
            Fail::NoneOperand => PyTypeError::new_err("unsupported operand type(s) for -: 'NoneType' and 'float'"),
            Fail::Value(m) => PyValueError::new_err(m),
            Fail::Overflow(m) => PyOverflowError::new_err(m),
        }
    }
}

// ------------------------------------------------------------------ Python semantics (this file only)

/// Python `min(a, b)`: `b` only when `b < a`.
#[inline]
fn py_min(a: f64, b: f64) -> f64 {
    if b < a { b } else { a }
}

/// Python `x ** 2` on a float (CPython `float_pow`): NaN and ±inf pass, 0 for a zero base, otherwise the C library's
/// `pow(|x|, 2.0)`, with OverflowError when a finite base overflows.
#[inline]
fn pow2(x: f64) -> R<f64> {
    if x == 0.0 {
        return Ok(0.0);
    }
    if x.is_nan() {
        return Ok(x);
    }
    if x.is_infinite() {
        return Ok(f64::INFINITY);
    }
    let y = black_box(x.abs()).powf(black_box(2.0));
    if y.is_infinite() {
        return Err(Fail::PowRange);
    }
    Ok(y)
}

/// Python `v ** e` for v > 0 and e > 0 (the only case `monte_carlo` reaches, behind `v > 0` and `years > 0`).
fn pow_pos(v: f64, e: f64) -> R<f64> {
    if e == 0.0 {
        return Ok(1.0);
    }
    if e.is_nan() {
        return Ok(if v == 1.0 { 1.0 } else { e });
    }
    if e.is_infinite() {
        return Ok(if v == 1.0 { 1.0 } else if v > 1.0 { f64::INFINITY } else { 0.0 });
    }
    if v.is_infinite() {
        return Ok(f64::INFINITY);
    }
    if v == 1.0 {
        return Ok(1.0);
    }
    let y = black_box(v).powf(black_box(e));
    if y.is_infinite() {
        return Err(Fail::PowRange);
    }
    Ok(y)
}

/// Python `math.exp(x)`: OverflowError when a finite argument overflows.
#[inline]
fn py_exp(x: f64) -> R<f64> {
    let y = x.exp();
    if y.is_infinite() && x.is_finite() {
        return Err(Fail::ExpRange);
    }
    Ok(y)
}

/// Python `int(x)` of a float (saturated to i64: the callers clamp or index with it, which gives the same result).
#[inline]
fn int_of(x: f64) -> R<i64> {
    if x.is_nan() {
        return Err(Fail::Value("cannot convert float NaN to integer"));
    }
    if x.is_infinite() {
        return Err(Fail::Overflow("cannot convert float infinity to integer"));
    }
    Ok(x.trunc() as i64)
}

/// Python list index `i` (negative from the end) into a list of `len` items.
#[inline]
fn at(len: usize, i: i64) -> R<usize> {
    at_wide(len, i as i128)
}

#[inline]
fn at_wide(len: usize, i: i128) -> R<usize> {
    let j = if i < 0 { i + len as i128 } else { i };
    if j < 0 || j >= len as i128 {
        return Err(Fail::Index);
    }
    Ok(j as usize)
}

/// Python slice `[a:b]` bounds (None = open end) of a list of `len` items.
fn slice_bounds(len: usize, a: Option<i64>, b: Option<i64>) -> (usize, usize) {
    let n = len as i64;
    let norm = |x: i64| if x < 0 { x.saturating_add(n).max(0) } else { x.min(n) };
    let s = a.map_or(0, norm);
    let e = b.map_or(n, norm);
    (s as usize, e.max(s) as usize)
}

/// `max(range(k), key=lambda j: p[j])`: the first index of the largest value (strict `>`).
fn argmax(p: &[f64], k: i64) -> R<i64> {
    if k <= 0 {
        return Err(Fail::Value("max() iterable argument is empty"));
    }
    let mut best = 0i64;
    let mut bv = p[at(p.len(), 0)?];
    for j in 1..k {
        let v = p[at(p.len(), j)?];
        if v > bv {
            best = j;
            bv = v;
        }
    }
    Ok(best)
}

// ------------------------------------------------------------------ argument readers

fn flt(x: &Bound<'_, PyAny>) -> Option<f64> {
    x.cast_exact::<PyFloat>().ok().map(|f| f.value())
}

fn opt_flt(x: &Bound<'_, PyAny>) -> Option<Option<f64>> {
    if x.is_none() { Some(None) } else { flt(x).map(Some) }
}

/// An exact int that fits in i64.
fn int(x: &Bound<'_, PyAny>) -> Option<i64> {
    x.cast_exact::<PyInt>().ok().and_then(|i| i.extract::<i64>().ok())
}

fn opt_int(x: &Bound<'_, PyAny>) -> Option<Option<i64>> {
    if x.is_none() { Some(None) } else { int(x).map(Some) }
}

/// An exact float, or an exact int small enough that every Python operation on it gives the float result.
fn num(x: &Bound<'_, PyAny>) -> Option<f64> {
    flt(x).or_else(|| int(x).filter(|i| i.unsigned_abs() <= 1 << 53).map(|i| i as f64))
}

fn opt_num(x: &Bound<'_, PyAny>) -> Option<Option<f64>> {
    if x.is_none() { Some(None) } else { num(x).map(Some) }
}

fn text(x: &Bound<'_, PyAny>) -> Option<String> {
    x.cast_exact::<PyString>().ok().and_then(|s| s.to_str().ok().map(str::to_owned))
}

fn boolean(x: &Bound<'_, PyAny>) -> Option<bool> {
    x.cast_exact::<PyBool>().ok().map(|b| b.is_true())
}

/// The items of an exact list or tuple, each read by `f`; None when the container or an item does not qualify.
fn seq<'py, T>(obj: &Bound<'py, PyAny>, f: impl Fn(&Bound<'py, PyAny>) -> Option<T>) -> Option<Vec<T>> {
    if let Ok(l) = obj.cast_exact::<PyList>() {
        let mut v = Vec::with_capacity(l.len());
        for x in l.iter() {
            v.push(f(&x)?);
        }
        Some(v)
    } else if let Ok(t) = obj.cast_exact::<PyTuple>() {
        let mut v = Vec::with_capacity(t.len());
        for x in t.iter() {
            v.push(f(&x)?);
        }
        Some(v)
    } else {
        None
    }
}

fn floats(obj: &Bound<'_, PyAny>) -> Option<Vec<f64>> {
    seq(obj, flt)
}

fn opt_floats(obj: &Bound<'_, PyAny>) -> Option<Vec<Option<f64>>> {
    seq(obj, opt_flt)
}

/// Unwraps an argument reader; None makes the kernel return None (the caller runs the Python reference).
macro_rules! need {
    ($e:expr) => {
        match $e {
            Some(v) => v,
            None => return Ok(None),
        }
    };
}

// ------------------------------------------------------------------ indicators

/// Twin of `rulebt._sma(x, n)`.
fn sma(x: &[f64], n: i64) -> R<Vec<Option<f64>>> {
    let len = x.len();
    let nf = n as f64;
    let mut out = Vec::with_capacity(len);
    let mut s = 0.0f64;
    for (i, &v) in x.iter().enumerate() {
        let i = i as i64;
        s += v;
        if i >= n {
            s -= x[at_wide(len, i as i128 - n as i128)?];
        }
        out.push(if i >= n.saturating_sub(1) { Some(py_div(s, nf)?) } else { None });
    }
    Ok(out)
}

/// rulebt._sma(x, n) -> SMA (None while warming up).
#[pyfunction]
fn rulebt_sma(py: Python<'_>, x: &Bound<'_, PyAny>, n: &Bound<'_, PyAny>) -> PyResult<Option<Vec<Option<f64>>>> {
    let x = need!(floats(x));
    let n = need!(int(n));
    Ok(Some(py.detach(move || sma(&x, n))?))
}

/// Twin of `rulebt._log_returns(c)`.
fn log_returns(c: &[f64]) -> R<Vec<Option<f64>>> {
    let mut out = Vec::with_capacity(c.len().max(1));
    out.push(None);
    for w in c.windows(2) {
        out.push(Some(py_log(py_div(w[1], w[0])?)?));
    }
    Ok(out)
}

/// rulebt._log_returns(c) -> [None, log returns…].
#[pyfunction]
fn rulebt_log_returns(py: Python<'_>, c: &Bound<'_, PyAny>) -> PyResult<Option<Vec<Option<f64>>>> {
    let c = need!(floats(c));
    Ok(Some(py.detach(move || log_returns(&c))?))
}

/// Twin of `rulebt._ewma_sigma(r, lam, seed)`.
fn ewma_sigma(r: &[Option<f64>], lam: f64, seed: i64) -> R<Vec<Option<f64>>> {
    let mut out = vec![None; r.len()];
    let mut var: Option<f64> = None;
    let mut buf: Vec<f64> = Vec::new();
    for (i, x) in r.iter().enumerate() {
        let Some(x) = *x else { continue };
        match var {
            None => {
                buf.push(x * x);
                if buf.len() as i64 == seed {
                    let v = py_sum(buf.iter().copied()) / seed as f64;
                    var = Some(v);
                    out[i] = Some(py_sqrt(v * ANN)?);
                }
            }
            Some(v) => {
                let v = lam * v + (1.0 - lam) * x * x;
                var = Some(v);
                out[i] = Some(py_sqrt(v * ANN)?);
            }
        }
    }
    Ok(out)
}

/// rulebt._ewma_sigma(r, lam, seed) -> annualised next-session σ (None until `seed` returns exist).
#[pyfunction]
fn rulebt_ewma_sigma(py: Python<'_>, r: &Bound<'_, PyAny>, lam: &Bound<'_, PyAny>, seed: &Bound<'_, PyAny>)
                     -> PyResult<Option<Vec<Option<f64>>>> {
    let r = need!(opt_floats(r));
    let lam = need!(flt(lam));
    let seed = need!(int(seed));
    Ok(Some(py.detach(move || ewma_sigma(&r, lam, seed))?))
}

/// `s[:4]` by code points.
fn head4(s: &str) -> &str {
    match s.char_indices().nth(4) {
        Some((b, _)) => &s[..b],
        None => s,
    }
}

/// Twin of `rulebt._refit_points(dates, first)`.
fn refit_points(dates: &[String], first: i64) -> R<Vec<i64>> {
    let n = dates.len() as i64;
    let mut pts = vec![first];
    let mut i = first.saturating_add(1);
    while i < n {
        let a = &dates[at(dates.len(), i)?];
        let b = &dates[at(dates.len(), i - 1)?];
        if head4(a) != head4(b) {
            pts.push(i);
        }
        i += 1;
    }
    Ok(pts)
}

/// rulebt._refit_points(dates, first) -> bar indices of the expanding refits.
#[pyfunction]
fn rulebt_refit_points(py: Python<'_>, dates: &Bound<'_, PyAny>, first: &Bound<'_, PyAny>) -> PyResult<Option<Vec<i64>>> {
    let dates = need!(seq(dates, text));
    let first = need!(int(first));
    Ok(Some(py.detach(move || refit_points(&dates, first))?))
}

/// One GARCH path segment: (j, end, start, mu, omega, alpha, beta, h0).
type GarchSeg = (i64, i64, i64, f64, f64, f64, f64, f64);

/// Twin of `rulebt._garch_paths(r, segs)`.
fn garch_paths(r: &[Option<f64>], segs: &[GarchSeg]) -> R<Vec<Option<f64>>> {
    let n = r.len();
    let mut out = vec![None; n];
    for &(j, end, start, mu, w, a, b, h0) in segs {
        let mut h = h0;
        let mut i = start;
        while i < end {
            let x = r[at(n, i)?].ok_or(Fail::NoneOperand)?;
            h = w + a * pow2(x - mu)? + b * h;
            if i >= j {
                out[at(n, i)?] = Some(py_sqrt(py_max(h, 0.0) * ANN)?);
            }
            i += 1;
        }
    }
    Ok(out)
}

/// rulebt._garch_paths(r, segs) -> annualised GARCH σ at each close of the segments (None elsewhere).
#[pyfunction]
fn rulebt_garch_paths(py: Python<'_>, r: &Bound<'_, PyAny>, segs: &Bound<'_, PyAny>) -> PyResult<Option<Vec<Option<f64>>>> {
    let r = need!(opt_floats(r));
    let segs = need!(seq(segs, |t| {
        let v = seq(t, |x| Some(x.clone()))?;
        if v.len() != 8 {
            return None;
        }
        Some((int(&v[0])?, int(&v[1])?, int(&v[2])?, num(&v[3])?, num(&v[4])?, num(&v[5])?, num(&v[6])?, num(&v[7])?))
    }));
    Ok(Some(py.detach(move || garch_paths(&r, &segs))?))
}

// ------------------------------------------------------------------ HMM filter between refits

/// Twin of `rulebt._clip_bounds(x)` (with CLIP_MADS as an argument) for finite input. None: a non-finite value would
/// reach the sorts.
fn clip_bounds(x: &[f64], clip_mads: f64) -> R<Option<Option<(f64, f64)>>> {
    if x.iter().any(|v| !v.is_finite()) {
        return Ok(None);
    }
    let mut nz: Vec<f64> = x.iter().copied().filter(|&v| v != 0.0).collect();
    if nz.is_empty() {
        return Ok(Some(None));
    }
    // finite, no zeros: a total order, and a stable sort gives Python's order
    nz.sort_by(|a, b| a.partial_cmp(b).unwrap());
    let median = |a: &[f64]| {
        let m = a.len();
        if m % 2 == 1 { a[m / 2] } else { 0.5 * (a[m / 2 - 1] + a[m / 2]) }
    };
    let med = median(&nz);
    let mut dev: Vec<f64> = nz.iter().map(|&v| (v - med).abs()).collect();
    // v - med of finite values is finite or ±inf, never NaN; abs leaves no -0.0
    dev.sort_by(|a, b| a.partial_cmp(b).unwrap());
    let mut sc = 1.4826 * median(&dev);
    if sc <= 0.0 {
        let len = nz.len() as f64;
        let mu = py_sum(nz.iter().copied()) / len;
        let mut sq = Vec::with_capacity(nz.len());
        for &v in &nz {
            sq.push(pow2(v - mu)?);
        }
        sc = py_sqrt(py_sum(sq) / len)?;
    }
    if sc <= 0.0 {
        return Ok(Some(None));
    }
    Ok(Some(Some((med - clip_mads * sc, med + clip_mads * sc))))
}

/// rulebt._clip_bounds(x) -> (bounds or None,), or None (caller runs Python): non-finite input or not exact floats.
type Bounds = Option<(f64, f64)>;

#[pyfunction]
fn rulebt_clip_bounds(py: Python<'_>, x: &Bound<'_, PyAny>, clip_mads: &Bound<'_, PyAny>) -> PyResult<Option<(Bounds,)>> {
    let x = need!(floats(x));
    let clip_mads = need!(num(clip_mads));
    Ok(py.detach(move || clip_bounds(&x, clip_mads))?.map(|b| (b,)))
}

/// The HMM parameters `_forward` reads, with its per-state constants.
struct Hmm {
    k: usize,
    means: Vec<f64>,
    nrm: Vec<f64>,
    iv: Vec<f64>,
    /// A row-major (a[i * k + j] = A[i][j]).
    a: Vec<f64>,
    pi: Vec<f64>,
}

impl Hmm {
    fn new(means: Vec<f64>, vars: &[f64], a: Vec<f64>, pi: Vec<f64>) -> R<Hmm> {
        // sd, nrm and iv are three list comprehensions in Python: their errors come in that order
        let mut sd = Vec::with_capacity(vars.len());
        for &v in vars {
            sd.push(py_sqrt(v)?);
        }
        let c = (2.0 * std::f64::consts::PI).sqrt();
        let mut nrm = Vec::with_capacity(sd.len());
        for &s in &sd {
            nrm.push(py_div(1.0, c * s)?);
        }
        let mut iv = Vec::with_capacity(vars.len());
        for &v in vars {
            iv.push(py_div(0.5, v)?);
        }
        Ok(Hmm { k: means.len(), means, nrm, iv, a, pi })
    }

    /// Twin of the loop of `rulebt._forward(xs, f, bounds, alpha0)`: `emit(t, α_t)` after each return.
    #[allow(clippy::needless_range_loop)] // index loops, as the Python comprehensions over range(K)
    fn forward(&self, xs: &[f64], bounds: Option<(f64, f64)>, alpha0: Option<Vec<f64>>,
               mut emit: impl FnMut(usize, &[f64]) -> R<()>) -> R<()> {
        let k = self.k;
        let mut have = alpha0.is_some();
        let mut a = alpha0.unwrap_or_else(|| vec![0.0; k]);
        let mut b = vec![0.0f64; k];
        let mut p = vec![0.0f64; k];
        for (t, &x0) in xs.iter().enumerate() {
            let mut x = x0;
            if let Some((lo, hi)) = bounds {
                if x != 0.0 {
                    x = py_min(py_max(x, lo), hi);
                }
            }
            if x == 0.0 {
                b.fill(1.0);
            } else {
                for j in 0..k {
                    b[j] = py_max(self.nrm[j] * py_exp((-pow2(x - self.means[j])?) * self.iv[j])?, 1e-300);
                }
            }
            if have {
                for j in 0..k {
                    p[j] = py_sum((0..k).map(|i| a[i] * self.a[i * k + j])) * b[j];
                }
            } else {
                for j in 0..k {
                    p[j] = self.pi[j] * b[j];
                }
            }
            let mut s = py_sum(p.iter().copied());
            if s == 0.0 {
                s = 1.0;
            }
            for j in 0..k {
                a[j] = p[j] / s;
            }
            have = true;
            emit(t, &a)?;
        }
        Ok(())
    }
}

/// (means, vars, A row-major, pi)
type HmmArgs = (Vec<f64>, Vec<f64>, Vec<f64>, Vec<f64>);

/// Reads (means, vars, A, pi) as `_forward` uses them; None unless they are exact floats of one K (A K × K).
fn read_hmm(means: &Bound<'_, PyAny>, vars: &Bound<'_, PyAny>, a: &Bound<'_, PyAny>, pi: &Bound<'_, PyAny>)
            -> Option<HmmArgs> {
    let means = floats(means)?;
    let k = means.len();
    let vars = floats(vars)?;
    let rows = seq(a, floats)?;
    let pi = floats(pi)?;
    if vars.len() != k || pi.len() != k || rows.len() != k || rows.iter().any(|r| r.len() != k) {
        return None;
    }
    Some((means, vars, rows.concat(), pi))
}

fn read_bounds(bounds: &Bound<'_, PyAny>) -> Option<Option<(f64, f64)>> {
    if bounds.is_none() {
        return Some(None);
    }
    let v = seq(bounds, flt)?;
    if v.len() != 2 {
        return None;
    }
    Some(Some((v[0], v[1])))
}

type Probs = Vec<Vec<f64>>;

/// rulebt._forward(xs, f, bounds, alpha0) with f's means / vars / A / pi -> filtered probabilities after each return.
#[pyfunction]
#[pyo3(signature = (xs, means, vars, a, pi, bounds, alpha0 = None))]
#[allow(clippy::too_many_arguments)]
fn rulebt_forward(py: Python<'_>, xs: &Bound<'_, PyAny>, means: &Bound<'_, PyAny>, vars: &Bound<'_, PyAny>,
                  a: &Bound<'_, PyAny>, pi: &Bound<'_, PyAny>, bounds: &Bound<'_, PyAny>,
                  alpha0: Option<&Bound<'_, PyAny>>) -> PyResult<Option<Probs>> {
    let xs = need!(floats(xs));
    let (means, vars, a, pi) = need!(read_hmm(means, vars, a, pi));
    let bounds = need!(read_bounds(bounds));
    let alpha0 = match alpha0 {
        Some(x) if !x.is_none() => {
            let v = need!(floats(x));
            if v.len() != means.len() {
                return Ok(None);
            }
            Some(v)
        }
        _ => None,
    };
    let out = py.detach(move || -> R<Probs> {
        let h = Hmm::new(means, &vars, a, pi)?;
        let mut out = Vec::with_capacity(xs.len());
        h.forward(&xs, bounds, alpha0, |_, p| {
            out.push(p.to_vec());
            Ok(())
        })?;
        Ok(out)
    })?;
    Ok(Some(out))
}

/// Twin of `rulebt._filtered_states_py(xs, f, bounds, k, skip)`: argmax over `range(k)` of the filtered probabilities,
/// from step `skip` on.
fn filtered_states(h: &Hmm, xs: &[f64], bounds: Option<(f64, f64)>, k: i64, skip: i64) -> R<Vec<i64>> {
    let (from, _) = slice_bounds(xs.len(), Some(skip), None);
    let mut out = Vec::with_capacity(xs.len() - from);
    h.forward(xs, bounds, None, |t, p| {
        if t >= from {
            out.push(argmax(p, k)?);
        }
        Ok(())
    })?;
    Ok(out)
}

/// rulebt._filtered_states_py(xs, f, bounds, k, skip) with f's means / vars / A / pi -> state index per step.
#[pyfunction]
#[allow(clippy::too_many_arguments)]
fn rulebt_forward_states(py: Python<'_>, xs: &Bound<'_, PyAny>, means: &Bound<'_, PyAny>, vars: &Bound<'_, PyAny>,
                         a: &Bound<'_, PyAny>, pi: &Bound<'_, PyAny>, bounds: &Bound<'_, PyAny>, k: &Bound<'_, PyAny>,
                         skip: &Bound<'_, PyAny>) -> PyResult<Option<Vec<i64>>> {
    let xs = need!(floats(xs));
    let (means, vars, a, pi) = need!(read_hmm(means, vars, a, pi));
    let bounds = need!(read_bounds(bounds));
    let k = need!(int(k));
    let skip = need!(int(skip));
    let out = py.detach(move || -> R<Vec<i64>> {
        let h = Hmm::new(means, &vars, a, pi)?;
        filtered_states(&h, &xs, bounds, k, skip)
    })?;
    Ok(Some(out))
}

// ------------------------------------------------------------------ signals

/// The active rules: MA cross (fast, slow), price vs SMA(n), momentum (months) and whether it is measured against
/// the CDI (`rulebt._rule_args`).
#[derive(Clone, Copy)]
struct Rules {
    ma: Option<(i64, i64)>,
    pma: Option<i64>,
    mom: Option<i64>,
    mom_cdi: bool,
}

/// (fast, slow, pma, mom, momref is CDI) as `_rule_args` builds it.
fn read_rules(t: &Bound<'_, PyAny>) -> Option<Rules> {
    let v = seq(t, |x| Some(x.clone()))?;
    if v.len() != 5 {
        return None;
    }
    let (f, s) = (opt_int(&v[0])?, opt_int(&v[1])?);
    let ma = match (f, s) {
        (Some(f), Some(s)) => Some((f, s)),
        (None, None) => None,
        _ => return None,
    };
    Some(Rules { ma, pma: opt_int(&v[2])?, mom: opt_int(&v[3])?, mom_cdi: boolean(&v[4])? })
}

/// The regime keys as "long" flags (`s.startswith(LONG_KEYS)`), None kept.
fn read_regime(regime: &Bound<'_, PyAny>, long_keys: &Bound<'_, PyAny>) -> Option<Option<Vec<Option<bool>>>> {
    if regime.is_none() {
        return Some(None);
    }
    let keys = seq(long_keys, text)?;
    let reg = seq(regime, |x| if x.is_none() { Some(None) } else { text(x).map(Some) })?;
    Some(Some(reg.into_iter().map(|s| s.map(|s| keys.iter().any(|k| s.starts_with(k.as_str())))).collect()))
}

/// Twin of `rulebt._directions(c, rules, cdi_idx, regime)`.
fn directions(c: &[f64], r: &Rules, cdi: Option<&[f64]>, regime: Option<&[Option<bool>]>) -> R<Vec<Option<i64>>> {
    let n = c.len();
    let mut parts: Vec<Vec<Option<i8>>> = Vec::new();
    if let Some((f, s)) = r.ma {
        let a = sma(c, f)?;
        let b = sma(c, s)?;
        parts.push((0..n).map(|i| match (a[i], b[i]) {
            (Some(x), Some(y)) => Some(if x > y { 1 } else { -1 }),
            _ => None,
        }).collect());
    }
    if let Some(p) = r.pma {
        let m = sma(c, p)?;
        parts.push((0..n).map(|i| m[i].map(|mv| if c[i] > mv { 1 } else { -1 })).collect());
    }
    if let Some(mom) = r.mom {
        let l = mom as i128 * 21;
        let cdi = if r.mom_cdi { cdi } else { None };
        let mut row = Vec::with_capacity(n);
        for i in 0..n {
            if (i as i128) < l {
                row.push(None);
                continue;
            }
            let back = i as i128 - l;
            let ret = py_div(c[i], c[at_wide(n, back)?])? - 1.0;
            let rf = match cdi {
                Some(x) => {
                    let now = x[at(x.len(), i as i64)?];
                    py_div(now, x[at_wide(x.len(), back)?])? - 1.0
                }
                None => 0.0,
            };
            row.push(Some(if ret > rf { 1 } else { -1 }));
        }
        parts.push(row);
    }
    if let Some(reg) = regime {
        parts.push(reg.iter().map(|s| s.map(|long| if long { 1 } else { -1 })).collect());
    }
    if parts.is_empty() {
        return Ok(vec![Some(1); n]);
    }
    let mut out = Vec::with_capacity(n);
    for i in 0..n {
        let (mut none, mut up, mut down) = (false, true, true);
        for p in &parts {
            match *p.get(i).ok_or(Fail::Index)? {
                None => none = true,
                Some(1) => down = false,
                Some(_) => up = false,
            }
        }
        out.push(if none {
            None
        } else if up {
            Some(1)
        } else if down {
            Some(-1)
        } else {
            Some(0)
        });
    }
    Ok(out)
}

/// rulebt._directions(c, rules, cdi_idx, regime), the rules as `_rule_args(rules)` -> +1 / −1 / 0 / None per close.
#[pyfunction]
fn rulebt_directions(py: Python<'_>, c: &Bound<'_, PyAny>, rules: &Bound<'_, PyAny>, cdi_idx: &Bound<'_, PyAny>,
                     regime: &Bound<'_, PyAny>, long_keys: &Bound<'_, PyAny>) -> PyResult<Option<Vec<Option<i64>>>> {
    let c = need!(floats(c));
    let rules = need!(read_rules(rules));
    let cdi = if cdi_idx.is_none() { None } else { Some(need!(floats(cdi_idx))) };
    let regime = need!(read_regime(regime, long_keys));
    Ok(Some(py.detach(move || directions(&c, &rules, cdi.as_deref(), regime.as_deref()))?))
}

/// Twin of `rulebt._targets(direction, sigma, side, vt, cap)` (`ls` = side is "LS").
fn targets(direction: &[Option<f64>], sigma: Option<&[Option<f64>]>, ls: bool, vt: Option<f64>, cap: f64)
           -> R<Vec<Option<f64>>> {
    let sigma = sigma.filter(|s| !s.is_empty());
    let mut out = Vec::with_capacity(direction.len());
    for (i, d) in direction.iter().enumerate() {
        let Some(mut d) = *d else {
            out.push(None);
            continue;
        };
        if d < 0.0 && !ls {
            d = 0.0;
        }
        let Some(vt) = vt else {
            out.push(Some(d));
            continue;
        };
        let s = match sigma {
            Some(sg) => sg[at(sg.len(), i as i64)?],
            None => None,
        };
        let Some(s) = s else {
            out.push(None);
            continue;
        };
        out.push(Some(if s > 0.0 { d * py_min(cap, vt / s) } else { d * cap }));
    }
    Ok(out)
}

/// (sigma, ls, vt, cap)
type TargetArgs = (Option<Vec<Option<f64>>>, bool, Option<f64>, f64);

/// The arguments of `targets` beyond the directions: (sigma, ls, vt, cap), None when they are not twinned types.
/// `cap` must be a float when it is used (an int cap gives int targets in Python); sigma is read only with a vt.
fn read_target_args(sigma: &Bound<'_, PyAny>, side: &Bound<'_, PyAny>, vt: &Bound<'_, PyAny>, cap: &Bound<'_, PyAny>)
                    -> Option<TargetArgs> {
    let ls = text(side)? == "LS";
    let vt = opt_num(vt)?;
    if vt.is_none() {
        return Some((None, ls, None, 0.0));
    }
    let cap = flt(cap)?;
    let sigma = if sigma.is_none() { None } else { Some(opt_floats(sigma)?) };
    Some((sigma, ls, vt, cap))
}

/// rulebt._targets(direction, sigma, side, vt, cap) -> desired exposure per close (None while warming up).
#[pyfunction]
fn rulebt_targets(py: Python<'_>, direction: &Bound<'_, PyAny>, sigma: &Bound<'_, PyAny>, side: &Bound<'_, PyAny>,
                  vt: &Bound<'_, PyAny>, cap: &Bound<'_, PyAny>) -> PyResult<Option<Vec<Option<f64>>>> {
    let dir = need!(seq(direction, opt_num));
    let (sigma, ls, vt, cap) = need!(read_target_args(sigma, side, vt, cap));
    Ok(Some(py.detach(move || targets(&dir, sigma.as_deref(), ls, vt, cap))?))
}

// ------------------------------------------------------------------ simulation

#[inline]
fn sgn(x: f64) -> i64 {
    (x > 1e-12) as i64 - (x < -1e-12) as i64
}

/// A trade as `simulate` records it. Prices and dates are looked up by the caller: entry at `entry_i` (the open of
/// that bar when `entry_open`, else its close); exit at `exit_i` (`exit_kind` 0 = open, 1 = close), or at the last
/// close for a trade still open at the end (`exit_kind` 2).
struct Trade {
    entry_i: i64,
    entry_open: bool,
    side: i64,
    exit_i: i64,
    exit_kind: u8,
    ret: f64,
    px_ret: f64,
    sessions: i64,
    open: bool,
}

struct Cur {
    entry_i: i64,
    entry_open: bool,
    entry_px: f64,
    side: i64,
    e0: f64,
    i0: i64,
}

#[derive(Default)]
struct Sim {
    eq: Vec<f64>,
    expo: Vec<f64>,
    held: Vec<f64>,
    trades: Vec<Trade>,
    costs: f64,
    turnover: f64,
    executions: i64,
    no_open: i64,
}

/// Cost parameters of `simulate`: k = (cost + slip) / 1e4, daily borrow fee, re-sizing band, execution at the open.
#[derive(Clone, Copy)]
struct SimCfg {
    k: f64,
    fee_d: f64,
    band: f64,
    exec_open: bool,
}

impl SimCfg {
    fn new(exec_mode: &str, cost_bps: f64, slip_bps: f64, borrow: f64, band: f64) -> SimCfg {
        SimCfg { k: (cost_bps + slip_bps) / 1e4, fee_d: borrow / 100.0 / ANN, band, exec_open: exec_mode == "OPEN" }
    }
}

struct TradeState {
    cur: Option<Cur>,
    trades: Vec<Trade>,
    costs: f64,
    traded_sum: f64,
    n_exec: i64,
    last: f64,
}

impl TradeState {
    /// Twin of `do_trade` inside `rulebt._simulate`.
    #[allow(clippy::too_many_arguments)]
    fn trade(&mut self, k: f64, i: i64, w: f64, e_pre: f64, a_pre: f64, px: f64, px_open: bool) -> R<(f64, f64)> {
        let traded = (w * e_pre - a_pre).abs();
        let cst = k * traded;
        let e_post = e_pre - cst;
        self.costs += py_div(cst, e_pre)?;
        self.traded_sum += py_div(traded, e_pre)?;
        self.n_exec += 1;
        let mut e0 = e_pre;
        let s = sgn(w);
        if let Some(cur) = &self.cur {
            if s != cur.side {
                let ret = py_div(e_post, cur.e0)? - 1.0;
                let px_ret = cur.side as f64 * (py_div(px, cur.entry_px)? - 1.0);
                self.trades.push(Trade {
                    entry_i: cur.entry_i, entry_open: cur.entry_open, side: cur.side, exit_i: i,
                    exit_kind: if px_open { 0 } else { 1 }, ret, px_ret, sessions: i - cur.i0, open: false,
                });
                self.cur = None;
                e0 = e_post; // a flip: the whole cost is charged to the trade that closes
            }
        }
        if self.cur.is_none() && s != 0 {
            self.cur = Some(Cur { entry_i: i, entry_open: px_open, entry_px: px, side: s, e0, i0: i });
        }
        self.last = w;
        Ok((e_post, w * e_post))
    }
}

/// Twin of `rulebt._simulate(dates, c, o, cash_r, want, start, …)` with `n` = len(dates); `o` is read only when
/// executing at the open.
fn simulate(c: &[f64], o: &[Option<f64>], cash_r: &[f64], want: &[Option<f64>], start: i64, n: i64, cfg: SimCfg)
            -> R<Sim> {
    let k = cfg.k;
    let (mut e, mut a) = (1.0f64, 0.0f64);
    let cap = n.saturating_sub(start).clamp(1, 1 << 20) as usize;
    let mut eq = Vec::with_capacity(cap);
    let mut expo = Vec::with_capacity(cap);
    let mut held = Vec::with_capacity(cap);
    eq.push(1.0);
    expo.push(0.0);
    let mut st = TradeState { cur: None, trades: Vec::new(), costs: 0.0, traded_sum: 0.0, n_exec: 0, last: 0.0 };
    let mut no_open = 0i64;
    let (lc, lo, lr, lw) = (c.len(), o.len(), cash_r.len(), want.len());
    let mut i = start.saturating_add(1);
    while i < n {
        let w = want[at(lw, i - 1)?].unwrap_or(0.0);
        let go = sgn(w) != sgn(st.last) || (w - st.last).abs() > cfg.band + 1e-12;
        let cash_int = cash_r[at(lr, i)?] * (e - py_max(a, 0.0));
        let fee = cfg.fee_d * py_max(-a, 0.0);
        held.push(if e != 0.0 { a / e } else { 0.0 });
        let oi = if cfg.exec_open { o[at(lo, i)?].filter(|&v| v != 0.0) } else { None };
        if let Some(ov) = oi {
            let mut a1 = py_div(a * ov, c[at(lc, i - 1)?])?;
            let mut e1 = (e - a) + a1;
            if go {
                (e1, a1) = st.trade(k, i, w, e1, a1, ov, true)?;
            }
            let a2 = py_div(a1 * c[at(lc, i)?], ov)?;
            e = (e1 - a1) + a2 + cash_int - fee;
            a = a2;
        } else {
            if cfg.exec_open && go {
                no_open += 1;
            }
            let ci = c[at(lc, i)?];
            let a1 = py_div(a * ci, c[at(lc, i - 1)?])?;
            e = (e - a) + a1 + cash_int - fee;
            a = a1;
            if go {
                (e, a) = st.trade(k, i, w, e, a, ci, false)?;
            }
        }
        if e <= 0.0 {
            // ruin: equity wiped out (only possible with leverage or shorts)
            e = 1e-12;
            a = 0.0;
        }
        eq.push(e);
        expo.push(py_div(a, e)?);
        i += 1;
    }
    if let Some(cur) = st.cur.take() {
        let last_c = c[at(lc, -1)?];
        let ret = py_div(eq[eq.len() - 1], cur.e0)? - 1.0;
        let px_ret = cur.side as f64 * (py_div(last_c, cur.entry_px)? - 1.0);
        st.trades.push(Trade {
            entry_i: cur.entry_i, entry_open: cur.entry_open, side: cur.side, exit_i: -1, exit_kind: 2, ret, px_ret,
            sessions: n - 1 - cur.i0, open: true,
        });
    }
    Ok(Sim { eq, expo, held, trades: st.trades, costs: st.costs, turnover: st.traded_sum, executions: st.n_exec, no_open })
}

/// (entry_i, entry_open, side, exit_i, exit_kind, ret, px_ret, sessions, open)
type TradeRow = (i64, bool, i64, i64, u8, f64, f64, i64, bool);
type SimOut = (Vec<f64>, Vec<f64>, Vec<f64>, Vec<TradeRow>, f64, f64, i64, i64);

/// (c, o, cash_r, exec_mode, cost_bps, slip_bps, borrow, band) as `simulate` takes them.
#[allow(clippy::type_complexity, clippy::too_many_arguments)]
fn read_sim_args(c: &Bound<'_, PyAny>, o: &Bound<'_, PyAny>, cash_r: &Bound<'_, PyAny>, exec_mode: &Bound<'_, PyAny>,
                 cost_bps: &Bound<'_, PyAny>, slip_bps: &Bound<'_, PyAny>, borrow: &Bound<'_, PyAny>,
                 band: &Bound<'_, PyAny>) -> Option<(Vec<f64>, Vec<Option<f64>>, Vec<f64>, SimCfg)> {
    let mode = text(exec_mode)?;
    let cfg = SimCfg::new(&mode, num(cost_bps)?, num(slip_bps)?, num(borrow)?, num(band)?);
    let c = floats(c)?;
    let o = if cfg.exec_open { opt_floats(o)? } else { Vec::new() };
    let cash_r = floats(cash_r)?;
    Some((c, o, cash_r, cfg))
}

/// rulebt._simulate(dates, c, o, cash_r, want, start, exec_mode, cost_bps, slip_bps, borrow, band) with n_dates =
/// len(dates) -> (equity, exposure, held, trade rows, costs, turnover, executions, no_open); the caller builds the
/// trade dicts (dates, prices and the exposure object from its own lists).
#[pyfunction]
#[allow(clippy::too_many_arguments)]
fn rulebt_simulate(py: Python<'_>, c: &Bound<'_, PyAny>, o: &Bound<'_, PyAny>, cash_r: &Bound<'_, PyAny>,
                   want: &Bound<'_, PyAny>, start: &Bound<'_, PyAny>, n_dates: &Bound<'_, PyAny>,
                   exec_mode: &Bound<'_, PyAny>, cost_bps: &Bound<'_, PyAny>, slip_bps: &Bound<'_, PyAny>,
                   borrow: &Bound<'_, PyAny>, band: &Bound<'_, PyAny>) -> PyResult<Option<SimOut>> {
    let (c, o, cash_r, cfg) = need!(read_sim_args(c, o, cash_r, exec_mode, cost_bps, slip_bps, borrow, band));
    let want = need!(opt_floats(want));
    let start = need!(int(start));
    let n = need!(int(n_dates));
    let s = py.detach(move || simulate(&c, &o, &cash_r, &want, start, n, cfg))?;
    let rows = s.trades.iter().map(|t| {
        (t.entry_i, t.entry_open, t.side, t.exit_i, t.exit_kind, t.ret, t.px_ret, t.sessions, t.open)
    }).collect();
    Ok(Some((s.eq, s.expo, s.held, rows, s.costs, s.turnover, s.executions, s.no_open)))
}

// ------------------------------------------------------------------ metrics

/// Twin of `rulebt._sortino(values, rf_index)`.
fn sortino(values: &[f64], rf_index: &[f64]) -> R<Option<f64>> {
    let rets: Vec<f64> = values.windows(2).filter(|w| w[0] != 0.0).map(|w| w[1] / w[0] - 1.0).collect();
    let mut rf = Vec::with_capacity(rf_index.len());
    for w in rf_index.windows(2) {
        rf.push(py_div(w[1], w[0])? - 1.0);
    }
    let ex: Vec<f64> = rets.iter().zip(&rf).map(|(r, f)| r - f).collect();
    if ex.is_empty() {
        return Ok(None);
    }
    let len = ex.len() as f64;
    let mut sq = Vec::with_capacity(ex.len());
    for &x in &ex {
        sq.push(pow2(py_min(x, 0.0))?);
    }
    let down = py_sqrt(py_sum(sq) / len * ANN)?;
    Ok(if down > 0.0 { Some(py_sum(ex.iter().copied()) / len * ANN / down) } else { None })
}

/// rulebt._sortino(values, rf_index) -> (Sortino or None,).
#[pyfunction]
fn rulebt_sortino(py: Python<'_>, values: &Bound<'_, PyAny>, rf_index: &Bound<'_, PyAny>) -> PyResult<Option<(Option<f64>,)>> {
    let values = need!(floats(values));
    let rf_index = need!(floats(rf_index));
    Ok(Some((py.detach(move || sortino(&values, &rf_index))?,)))
}

/// Twin of `rulebt._held_stats(exposure_held)`: (exposure, time_in_market, long_share, short_share).
fn held_stats(x: &[f64]) -> (f64, f64, f64, f64) {
    let n = x.len().max(1) as f64;
    let count = |f: &dyn Fn(f64) -> bool| x.iter().filter(|&&v| f(v)).count() as f64;
    (py_sum(x.iter().map(|v| v.abs())) / n, count(&|v| v.abs() > 1e-9) / n, count(&|v| v > 1e-9) / n,
     count(&|v| v < -1e-9) / n)
}

/// rulebt._held_stats(exposure_held) -> (exposure, time_in_market, long_share, short_share).
#[pyfunction]
fn rulebt_held_stats(py: Python<'_>, held: &Bound<'_, PyAny>) -> PyResult<Option<(f64, f64, f64, f64)>> {
    let held = need!(floats(held));
    Ok(Some(py.detach(move || held_stats(&held))))
}

// ------------------------------------------------------------------ Monte Carlo

/// Twin of `rulebt._quantile(xs, q)` for NaN-free input (the sort order of a NaN is timsort's).
fn quantile(xs: &[f64], q: f64) -> R<f64> {
    let mut s = xs.to_vec();
    s.sort_by(|a, b| a.partial_cmp(b).unwrap());
    let len = s.len() as i64;
    let pos = q * (len - 1) as f64;
    let lo = int_of(pos.floor())?;
    let hi = { let b = len - 1; let a = lo.saturating_add(1); if b < a { b } else { a } };
    let s_lo = s[at(s.len(), lo)?];
    let s_hi = s[at(s.len(), hi)?];
    Ok(s_lo + (s_hi - s_lo) * (pos - lo as f64))
}

/// rulebt._quantile(xs, q) -> linear-interpolated quantile; None for NaN input.
#[pyfunction]
fn rulebt_quantile(py: Python<'_>, xs: &Bound<'_, PyAny>, q: &Bound<'_, PyAny>) -> PyResult<Option<f64>> {
    let xs = need!(floats(xs));
    let q = need!(num(q));
    if xs.iter().any(|v| v.is_nan()) {
        return Ok(None);
    }
    Ok(Some(py.detach(move || quantile(&xs, q))?))
}

/// Twin of `rulebt._hist(xs, bins)`: (edges, counts).
fn hist(xs: &[f64], bins: i64) -> R<(Vec<f64>, Vec<i64>)> {
    if xs.is_empty() {
        return Err(Fail::Value("min() iterable argument is empty"));
    }
    let (mut lo, mut hi) = (xs[0], xs[0]);
    for &x in &xs[1..] {
        if x < lo {
            lo = x;
        }
    }
    for &x in &xs[1..] {
        if x > hi {
            hi = x;
        }
    }
    if hi - lo < 1e-12 {
        hi = lo + 1e-6;
    }
    let w = py_div(hi - lo, bins as f64)?;
    let mut cnt = vec![0i64; bins.max(0) as usize];
    let len = cnt.len();
    for &x in xs {
        let j = int_of(py_div(x - lo, w)?)?;
        let top = bins - 1;
        cnt[at(len, if j < top { j } else { top })?] += 1;
    }
    let edges = (0..bins.saturating_add(1).max(0)).map(|i| lo + w * i as f64).collect();
    Ok((edges, cnt))
}

/// rulebt._hist(xs, bins) -> (edges, counts).
#[pyfunction]
fn rulebt_hist(py: Python<'_>, xs: &Bound<'_, PyAny>, bins: &Bound<'_, PyAny>) -> PyResult<Option<(Vec<f64>, Vec<i64>)>> {
    let xs = need!(floats(xs));
    let bins = need!(int(bins));
    Ok(Some(py.detach(move || hist(&xs, bins))?))
}

type Paths = (Vec<f64>, Vec<f64>, Vec<f64>);

/// Twin of `rulebt._mc_paths(rets, years, n_paths, block, seed)`: (CAGR, max drawdown, final value) per path.
/// Python loops forever when block < 1 (and there are returns and paths): this raises ValueError instead.
fn mc_paths(rets: &[f64], years: f64, n_paths: i64, block: i64, seed: i64) -> R<Paths> {
    let mut rng = PyRandom::new(seed as i128);
    let n = rets.len() as i64;
    if block < 1 && n > 0 && n_paths > 0 {
        return Err(Fail::Value("block must be >= 1"));
    }
    let m = n_paths.max(0) as usize;
    let (mut cagrs, mut mdds, mut finals) = (Vec::with_capacity(m), Vec::with_capacity(m), Vec::with_capacity(m));
    for _ in 0..m {
        let (mut v, mut peak, mut mdd, mut got) = (1.0f64, 1.0f64, 0.0f64, 0i64);
        while got < n {
            let u = rng.randrange(n as u64) as i64;
            let take = if n - got < block { n - got } else { block };
            for j in 0..take {
                v *= 1.0 + rets[((u + j) % n) as usize];
                if v > peak {
                    peak = v;
                } else if v / peak - 1.0 < mdd {
                    mdd = v / peak - 1.0;
                }
            }
            got += take;
        }
        finals.push(v);
        cagrs.push(if years > 0.0 && v > 0.0 { pow_pos(v, 1.0 / years)? - 1.0 } else { -1.0 });
        mdds.push(mdd);
    }
    Ok((cagrs, mdds, finals))
}

/// rulebt._mc_paths(rets, years, n_paths, block, seed) -> (cagrs, mdds, finals).
#[pyfunction]
fn rulebt_mc_paths(py: Python<'_>, rets: &Bound<'_, PyAny>, years: &Bound<'_, PyAny>, n_paths: &Bound<'_, PyAny>,
                   block: &Bound<'_, PyAny>, seed: &Bound<'_, PyAny>) -> PyResult<Option<Paths>> {
    let rets = need!(floats(rets));
    let years = need!(num(years));
    let n_paths = need!(int(n_paths));
    let block = need!(int(block));
    let seed = need!(int(seed));
    Ok(Some(py.detach(move || mc_paths(&rets, years, n_paths, block, seed))?))
}

// ------------------------------------------------------------------ walk-forward

/// The daily returns and exposures of every parameter set of a walk-forward grid (`rulebt._wf_runs`), kept in Rust
/// for `select` (`rulebt._wf_select`).
#[pyclass(frozen, module = "personalbb_worker._pbbnative", name = "RulebtWfRuns")]
struct WfRuns {
    rets: Vec<Vec<f64>>,
    expos: Vec<Vec<f64>>,
}

/// In-sample Sharpe of `sharpe` inside `rulebt._wf_select`: daily excess over rf on the returns before `a`.
fn wf_sharpe(r: &[f64], rf: &[f64], a: i64) -> R<f64> {
    let m_len = slice_bounds(r.len(), None, Some(a)).1.min(slice_bounds(rf.len(), None, Some(a)).1);
    if m_len < 60 {
        return Ok(f64::NEG_INFINITY);
    }
    let ex: Vec<f64> = (0..m_len).map(|t| r[t] - rf[t]).collect();
    let len = m_len as f64;
    let m = py_sum(ex.iter().copied()) / len;
    let mut sq = Vec::with_capacity(m_len);
    for &x in &ex {
        sq.push(pow2(x - m)?);
    }
    let sd = py_sqrt(py_sum(sq) / (m_len - 1) as f64)?;
    Ok(if sd > 0.0 { m / sd * ANN.sqrt() } else { f64::NEG_INFINITY })
}

type Pick = (i64, f64, Option<f64>);

/// Twin of `rulebt._wf_select(rets, expos, rf, spans, k)`: per span (best set, its score, its return) and the
/// stitched equity.
fn wf_select(rets: &[Vec<f64>], expos: &[Vec<f64>], rf: &[f64], spans: &[(i64, i64)], k: f64) -> R<(Vec<Pick>, Vec<f64>)> {
    let mut stitched: Vec<f64> = Vec::new();
    let mut picks = Vec::with_capacity(spans.len());
    let mut prev: Option<usize> = None;
    for &(a, b) in spans {
        let mut scores = Vec::with_capacity(rets.len());
        for r in rets {
            scores.push(wf_sharpe(r, rf, a)?);
        }
        let best = argmax(&scores, rets.len() as i64)? as usize;
        let (s0, s1) = slice_bounds(rets[best].len(), Some(a), Some(b));
        let mut seg = rets[best][s0..s1].to_vec();
        if let Some(p) = prev {
            if p != best && !seg.is_empty() {
                let x = expos[best][at(expos[best].len(), a)?];
                let dpos = (x - expos[p][at(expos[p].len(), a)?]).abs();
                seg[0] = (1.0 + seg[0]) * (1.0 - k * dpos) - 1.0;
            }
        }
        stitched.extend_from_slice(&seg);
        let ret = if seg.is_empty() {
            None
        } else {
            let mut p = 1.0f64;
            for &x in &seg {
                p *= 1.0 + x;
            }
            Some(p - 1.0)
        };
        picks.push((best as i64, scores[best], ret));
        prev = Some(best);
    }
    let mut eq = Vec::with_capacity(stitched.len() + 1);
    eq.push(1.0f64);
    for &x in &stitched {
        let last = eq[eq.len() - 1];
        eq.push(last * (1.0 + x));
    }
    Ok((picks, eq))
}

#[pymethods]
impl WfRuns {
    fn __len__(&self) -> usize {
        self.rets.len()
    }

    /// (returns, exposure) of parameter set j, as `_wf_runs` lists them.
    fn run(&self, j: usize) -> PyResult<(Vec<f64>, Vec<f64>)> {
        match (self.rets.get(j), self.expos.get(j)) {
            (Some(r), Some(e)) => Ok((r.clone(), e.clone())),
            _ => Err(PyIndexError::new_err("list index out of range")),
        }
    }

    /// rulebt._wf_select(rets, expos, rf, spans, k) on these runs -> ([(best, score, ret or None)], equity); None
    /// when an argument is not of the twinned types.
    fn select(&self, py: Python<'_>, rf: &Bound<'_, PyAny>, spans: &Bound<'_, PyAny>, k: &Bound<'_, PyAny>)
              -> PyResult<Option<(Vec<Pick>, Vec<f64>)>> {
        let rf = need!(floats(rf));
        let spans = need!(seq(spans, |t| {
            let v = seq(t, int)?;
            if v.len() == 2 { Some((v[0], v[1])) } else { None }
        }));
        let k = need!(num(k));
        Ok(Some(py.detach(|| wf_select(&self.rets, &self.expos, &rf, &spans, k))?))
    }

    /// rulebt._wf_trials(self, combos, rf) without the bookkeeping fields: (annualised Sharpe of each run's daily
    /// excess returns, or None when flat; the overfit.pbo_cscv dict of the days × runs excess-return matrix with
    /// n_blocks / max_combinations / seed / PBO_WORK / PBO_MIN_ROWS_PER_BLOCK as passed). None (the Python reference
    /// answers, PBO's ValueError included): fewer than 2 runs, an rf item that is not an exact finite float, a
    /// non-finite excess return, an overflow, or a matrix pbo_cscv rejects.
    #[allow(clippy::too_many_arguments, clippy::type_complexity)]
    fn trials<'py>(&self, py: Python<'py>, rf: &Bound<'py, PyAny>, ann: &Bound<'py, PyAny>,
                   n_blocks: &Bound<'py, PyAny>, max_combinations: &Bound<'py, PyAny>, seed: &Bound<'py, PyAny>,
                   work: u64, min_rows: usize) -> PyResult<Option<(Vec<Option<f64>>, Bound<'py, pyo3::types::PyDict>)>> {
        let rf = need!(floats(rf));
        let ann = need!(num(ann));
        let (s, mc, seed_v) = need!(crate::overfit::pbo_args(n_blocks, max_combinations, seed));
        if self.rets.len() < 2 || rf.iter().any(|v| !v.is_finite()) || ann < 0.0 {
            return Ok(None);
        }
        let rets = &self.rets;
        let res = py.detach(|| -> Option<(Vec<Option<f64>>, crate::overfit::Pbo)> {
            // ex = [[x - f for x, f in zip(r, rf)] for r in series]
            let ex: Vec<Vec<f64>> = rets.iter().map(|r| r.iter().zip(&rf).map(|(x, f)| x - f).collect()).collect();
            if ex.iter().flatten().any(|v| !v.is_finite()) {
                return None;
            }
            let mut sharpes = Vec::with_capacity(ex.len());
            for e in &ex {
                let n = e.len();
                if n < 2 {
                    sharpes.push(None);
                    continue;
                }
                let m = py_sum(e.iter().copied()) / n as f64;
                let mut sq = Vec::with_capacity(n);
                for &x in e {
                    sq.push(crate::pyfloat::py_fpow(x - m, 2.0)?);
                }
                let sd = (py_sum(sq) / (n - 1) as f64).sqrt();
                sharpes.push(if sd != 0.0 { Some(m / sd * ann.sqrt()) } else { None });
            }
            // list(zip(*ex)): rows = days, columns = runs, as long as the shortest run
            let t = ex.iter().map(Vec::len).min().unwrap_or(0);
            if t == 0 {
                return None;
            }
            let rows: Vec<Vec<f64>> = (0..t).map(|i| ex.iter().map(|e| e[i]).collect()).collect();
            let p = crate::overfit::pbo_core(&rows, s, mc, seed_v, work, min_rows)?;
            Some((sharpes, p))
        });
        let Some((sharpes, p)) = res else { return Ok(None) };
        Ok(Some((sharpes, crate::overfit::pbo_dict(py, &p, n_blocks, seed)?)))
    }
}

/// rulebt._wf_runs(dates, c, o, cash_r, cdi_idx, rule_sets, regime, sigma, side, vt, cap, start, sim_kw) with the
/// rule sets as `_rule_args` tuples, n_dates = len(dates) and sim_kw spread -> RulebtWfRuns (None: Python path).
#[pyfunction]
#[allow(clippy::too_many_arguments)]
fn rulebt_wf_runs(py: Python<'_>, c: &Bound<'_, PyAny>, o: &Bound<'_, PyAny>, cash_r: &Bound<'_, PyAny>,
                  cdi_idx: &Bound<'_, PyAny>, rule_sets: &Bound<'_, PyAny>, regime: &Bound<'_, PyAny>,
                  long_keys: &Bound<'_, PyAny>, sigma: &Bound<'_, PyAny>, side: &Bound<'_, PyAny>,
                  vt: &Bound<'_, PyAny>, cap: &Bound<'_, PyAny>, start: &Bound<'_, PyAny>, n_dates: &Bound<'_, PyAny>,
                  exec_mode: &Bound<'_, PyAny>, cost_bps: &Bound<'_, PyAny>, slip_bps: &Bound<'_, PyAny>,
                  borrow: &Bound<'_, PyAny>, band: &Bound<'_, PyAny>) -> PyResult<Option<WfRuns>> {
    let (c, o, cash_r, cfg) = need!(read_sim_args(c, o, cash_r, exec_mode, cost_bps, slip_bps, borrow, band));
    let sets = need!(seq(rule_sets, read_rules));
    let cdi = if cdi_idx.is_none() { None } else { Some(need!(floats(cdi_idx))) };
    let regime = need!(read_regime(regime, long_keys));
    let (sigma, ls, vt, cap) = need!(read_target_args(sigma, side, vt, cap));
    let start = need!(int(start));
    let n = need!(int(n_dates));
    let runs = py.detach(move || -> R<WfRuns> {
        let mut rets = Vec::with_capacity(sets.len());
        let mut expos = Vec::with_capacity(sets.len());
        for rules in &sets {
            let d = directions(&c, rules, cdi.as_deref(), regime.as_deref())?;
            let d: Vec<Option<f64>> = d.into_iter().map(|v| v.map(|x| x as f64)).collect();
            let w = targets(&d, sigma.as_deref(), ls, vt, cap)?;
            let s = simulate(&c, &o, &cash_r, &w, start, n, cfg)?;
            let mut r = Vec::with_capacity(s.eq.len().saturating_sub(1));
            for p in s.eq.windows(2) {
                r.push(py_div(p[1], p[0])? - 1.0);
            }
            rets.push(r);
            expos.push(s.expo);
        }
        Ok(WfRuns { rets, expos })
    })?;
    Ok(Some(runs))
}

/// Adds this file's kernels to the extension module.
pub(crate) fn register(m: &Bound<'_, PyModule>) -> PyResult<()> {
    m.add_function(wrap_pyfunction!(rulebt_sma, m)?)?;
    m.add_function(wrap_pyfunction!(rulebt_log_returns, m)?)?;
    m.add_function(wrap_pyfunction!(rulebt_ewma_sigma, m)?)?;
    m.add_function(wrap_pyfunction!(rulebt_refit_points, m)?)?;
    m.add_function(wrap_pyfunction!(rulebt_garch_paths, m)?)?;
    m.add_function(wrap_pyfunction!(rulebt_clip_bounds, m)?)?;
    m.add_function(wrap_pyfunction!(rulebt_forward, m)?)?;
    m.add_function(wrap_pyfunction!(rulebt_forward_states, m)?)?;
    m.add_function(wrap_pyfunction!(rulebt_directions, m)?)?;
    m.add_function(wrap_pyfunction!(rulebt_targets, m)?)?;
    m.add_function(wrap_pyfunction!(rulebt_simulate, m)?)?;
    m.add_function(wrap_pyfunction!(rulebt_sortino, m)?)?;
    m.add_function(wrap_pyfunction!(rulebt_held_stats, m)?)?;
    m.add_function(wrap_pyfunction!(rulebt_quantile, m)?)?;
    m.add_function(wrap_pyfunction!(rulebt_hist, m)?)?;
    m.add_function(wrap_pyfunction!(rulebt_mc_paths, m)?)?;
    m.add_function(wrap_pyfunction!(rulebt_wf_runs, m)?)?;
    m.add_class::<WfRuns>()?;
    Ok(())
}
