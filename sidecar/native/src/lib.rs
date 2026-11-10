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
//! Change a kernel only together with its Python twin (named on each function), then run the parity tests.

use std::hint::black_box;

use pyo3::exceptions::{PyValueError, PyZeroDivisionError};
use pyo3::prelude::*;

/// Bumped whenever a signature or a result changes; `native.py` refuses a build with another value.
const ABI_VERSION: u32 = 1;

// ------------------------------------------------------------------ CPython float semantics

/// CPython ≥ 3.12 `sum()` over floats: the first item is added to the int 0 without compensation, the rest with
/// Neumaier's improved Kahan–Babuška step; the compensation is added at the end only when it is non-zero and finite.
#[inline]
fn py_sum<I: IntoIterator<Item = f64>>(items: I) -> f64 {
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
fn py_max(a: f64, b: f64) -> f64 {
    if b > a { b } else { a }
}

/// Python `x ** 2` on a float (CPython `float_pow`): 0.0 for a zero base, otherwise the C library's
/// `pow(|x|, 2.0)` (the sign is dropped by CPython itself for an even exponent).
#[inline]
fn py_pow2(x: f64) -> f64 {
    if x == 0.0 {
        return 0.0;
    }
    x.abs().powf(black_box(2.0))
}

/// Python `math.sqrt(x)`: ValueError for x < 0.
#[inline]
fn py_sqrt(x: f64) -> Result<f64, KernelError> {
    if x < 0.0 {
        return Err(KernelError::LogDomain);
    }
    Ok(x.sqrt())
}

/// Python `math.log(x)`: ValueError for x ≤ 0, NaN passes through.
#[inline]
fn py_log(x: f64) -> Result<f64, KernelError> {
    if x <= 0.0 {
        return Err(KernelError::LogDomain);
    }
    Ok(x.ln())
}

/// Python `a / b` on floats: ZeroDivisionError when b == 0.
#[inline]
fn py_div(a: f64, b: f64) -> Result<f64, KernelError> {
    if b == 0.0 {
        return Err(KernelError::ZeroDivision);
    }
    Ok(a / b)
}

#[derive(Debug)]
enum KernelError {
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

// ------------------------------------------------------------------ GARCH(1,1)

/// Twin of `garch.nll(omega, alpha, beta, e2, h0)`.
fn garch_nll(e2: &[f64], omega: f64, alpha: f64, beta: f64, h0: f64) -> f64 {
    let mut h = h0;
    let mut s = 0.0f64;
    for &x in e2 {
        if h <= 1e-300 {
            return f64::INFINITY;
        }
        s += h.ln() + x / h;
        h = omega + alpha * x + beta * h;
    }
    let log_2pi = black_box(2.0 * std::f64::consts::PI).ln();
    0.5 * (s + (e2.len() as f64) * log_2pi)
}

/// Squared residuals held on the Rust side, so the optimiser's thousands of likelihood calls pay no list
/// conversion. `nll` releases the GIL while it runs.
#[pyclass(frozen, module = "personalbb_worker._pbbnative")]
struct GarchSeries {
    e2: Vec<f64>,
}

#[pymethods]
impl GarchSeries {
    #[new]
    fn new(e2: Vec<f64>) -> Self {
        GarchSeries { e2 }
    }

    fn __len__(&self) -> usize {
        self.e2.len()
    }

    /// garch.nll(omega, alpha, beta, e2, h0) on the stored e2.
    fn nll(&self, py: Python<'_>, omega: f64, alpha: f64, beta: f64, h0: f64) -> f64 {
        let e2 = &self.e2;
        py.detach(|| garch_nll(e2, omega, alpha, beta, h0))
    }
}

// ------------------------------------------------------------------ HMM: k-means initialisation

/// Twin of the Lloyd rounds in `regimes._kmeans_rounds(f1, f2, cents, rounds)`: label per observation.
fn kmeans_rounds(f1: &[f64], f2: &[f64], cents: &mut [[f64; 2]], rounds: usize) -> Vec<usize> {
    let n = f1.len();
    let k = cents.len();
    let mut lab = vec![0usize; n];
    for r in 0..rounds {
        let mut new = Vec::with_capacity(n);
        for t in 0..n {
            // min(range(k), key=d): the first j with the smallest distance (strict <)
            let d = |j: usize| py_pow2(f1[t] - cents[j][0]) + py_pow2(f2[t] - cents[j][1]);
            let (mut best_j, mut best) = (0usize, d(0));
            for j in 1..k {
                let v = d(j);
                if v < best {
                    best_j = j;
                    best = v;
                }
            }
            new.push(best_j);
        }
        if new == lab && r > 0 {
            break;
        }
        lab = new;
        for (j, cent) in cents.iter_mut().enumerate() {
            let idx: Vec<usize> = (0..n).filter(|&t| lab[t] == j).collect();
            if !idx.is_empty() {
                let len = idx.len() as f64;
                *cent = [py_sum(idx.iter().map(|&i| f1[i])) / len, py_sum(idx.iter().map(|&i| f2[i])) / len];
            }
        }
    }
    lab
}

/// regimes._kmeans_rounds(f1, f2, cents, rounds) -> labels. `cents` is k pairs [f1, f2].
#[pyfunction]
fn hmm_kmeans(py: Python<'_>, f1: Vec<f64>, f2: Vec<f64>, cents: Vec<[f64; 2]>, rounds: usize) -> PyResult<Vec<usize>> {
    if cents.is_empty() {
        return Err(PyValueError::new_err("min() arg is an empty sequence"));
    }
    if f1.len() != f2.len() {
        return Err(KernelError::Shape("f1 and f2 differ in length").into());
    }
    let mut cents = cents;
    Ok(py.detach(move || kmeans_rounds(&f1, &f2, &mut cents, rounds)))
}

// ------------------------------------------------------------------ HMM: Baum–Welch

/// Twin of `regimes._emissions(x, means, vars_, mask)`: K columns of T, column-major (b[j*T + t]).
fn emissions(x: &[f64], means: &[f64], vars: &[f64], mask: &[i64]) -> Result<Vec<f64>, KernelError> {
    let t_n = x.len();
    let mut b = Vec::with_capacity(means.len() * t_n);
    let two_pi = 2.0 * std::f64::consts::PI;
    for (&m, &v) in means.iter().zip(vars) {
        let iv = py_div(0.5, v)?;
        let nrm = py_div(1.0, py_sqrt(two_pi * v)?)?;
        for (t, &xt) in x.iter().enumerate() {
            let val = py_max(nrm * (-(xt - m) * (xt - m) * iv).exp(), 1e-300);
            b.push(if mask[t] != 0 { val } else { 1.0 });
        }
    }
    Ok(b)
}

/// Scaled forward-backward, twin of `regimes._forward_backward`. Row-major T×K outputs (alpha[t*K + j]); w[0] is
/// unused, as in Python.
struct Fb {
    alpha: Vec<f64>,
    beta: Vec<f64>,
    w: Vec<f64>,
    ll: f64,
}

fn forward_backward(b: &[f64], a: &[f64], pi: &[f64], k: usize, t_n: usize) -> Result<Fb, KernelError> {
    let mut alpha = vec![0.0f64; t_n * k];
    let mut c = vec![0.0f64; t_n];
    let mut buf = vec![0.0f64; k];
    for j in 0..k {
        buf[j] = pi[j] * b[j * t_n];
    }
    let s = py_sum(buf.iter().copied());
    c[0] = s;
    for j in 0..k {
        alpha[j] = py_div(buf[j], s)?;
    }
    for t in 1..t_n {
        let (done, rest) = alpha.split_at_mut(t * k);
        let prev = &done[(t - 1) * k..];
        for j in 0..k {
            // sum(map(mul, prev, AT[j])) * B_j(t), AT[j][i] = A[i][j]
            buf[j] = py_sum((0..k).map(|i| prev[i] * a[i * k + j])) * b[j * t_n + t];
        }
        let s = py_sum(buf.iter().copied());
        c[t] = s;
        for j in 0..k {
            rest[j] = py_div(buf[j], s)?;
        }
    }
    let mut beta = vec![0.0f64; t_n * k];
    for j in 0..k {
        beta[(t_n - 1) * k + j] = 1.0;
    }
    let mut w = vec![0.0f64; t_n * k];
    for t in (1..t_n).rev() {
        let ct = c[t];
        for j in 0..k {
            w[t * k + j] = py_div(b[j * t_n + t] * beta[t * k + j], ct)?;
        }
        for i in 0..k {
            beta[(t - 1) * k + i] = py_sum((0..k).map(|j| a[i * k + j] * w[t * k + j]));
        }
    }
    let mut logs = Vec::with_capacity(t_n);
    for &v in &c {
        logs.push(py_log(v)?);
    }
    let ll = py_sum(logs);
    Ok(Fb { alpha, beta, w, ll })
}

struct Em {
    means: Vec<f64>,
    vars: Vec<f64>,
    a: Vec<f64>,
    pi: Vec<f64>,
    gamma: Vec<f64>,
    ll: f64,
    iterations: i64,
    converged: bool,
}

/// Twin of `regimes._em(x, mask, means, vars_, A, pi, floor, max_iter, tol)`.
#[allow(clippy::too_many_arguments)]
fn em(x: &[f64], mask: &[i64], mut means: Vec<f64>, mut vars: Vec<f64>, mut a: Vec<f64>, mut pi: Vec<f64>,
      floor: f64, max_iter: i64, tol: f64) -> Result<Em, KernelError> {
    let k = means.len();
    let t_n = x.len();
    let stop = tol * (t_n as f64);
    let mut ll_old = f64::NEG_INFINITY;
    let mut converged = false;
    let mut iterations = 0i64;
    let mut it = 1i64;
    while it <= max_iter {
        iterations = it;
        let b = emissions(x, &means, &vars, mask)?;
        let fb = forward_backward(&b, &a, &pi, k, t_n)?;
        // γ columns: gcols[i][t] = α̂_t(i) β̂_t(i)
        let mut gcols = vec![0.0f64; k * t_n];
        for i in 0..k {
            for t in 0..t_n {
                gcols[i * t_n + t] = fb.alpha[t * k + i] * fb.beta[t * k + i];
            }
        }
        // ξ: new A_ij ∝ A_ij Σ_t α̂_t(i) w_{t+1}(j)
        let mut new_a = vec![0.0f64; k * k];
        let mut row = vec![0.0f64; k];
        for i in 0..k {
            for j in 0..k {
                row[j] = a[i * k + j] * py_sum((0..t_n - 1).map(|t| fb.alpha[t * k + i] * fb.w[(t + 1) * k + j]));
            }
            let s = py_sum(row.iter().copied());
            for j in 0..k {
                new_a[i * k + j] = if s > 0.0 { row[j] / s } else { a[i * k + j] };
            }
        }
        let mut new_means = Vec::with_capacity(k);
        let mut new_vars = Vec::with_capacity(k);
        let mut g = vec![0.0f64; t_n];
        for j in 0..k {
            for t in 0..t_n {
                g[t] = gcols[j * t_n + t] * (mask[t] as f64); // missing (zero) returns carry no weight
            }
            let sg = py_sum(g.iter().copied());
            if sg < 1e-9 {
                new_means.push(means[j]);
                new_vars.push(vars[j]);
                continue;
            }
            let m = py_sum(g.iter().zip(x).map(|(&gi, &xi)| gi * xi)) / sg;
            let v = py_sum(g.iter().zip(x).map(|(&gi, &xi)| gi * (xi - m) * (xi - m))) / sg;
            new_means.push(m);
            new_vars.push(py_max(v, floor));
        }
        let s0 = py_sum((0..k).map(|i| gcols[i * t_n]));
        let mut new_pi = Vec::with_capacity(k);
        for i in 0..k {
            new_pi.push(py_div(gcols[i * t_n], s0)?);
        }
        pi = new_pi;
        means = new_means;
        vars = new_vars;
        a = new_a;
        if fb.ll - ll_old < stop {
            converged = true;
            break;
        }
        ll_old = fb.ll;
        it += 1;
    }
    // final E-step at the returned parameters (γ and LL consistent with them)
    let fb = forward_backward(&emissions(x, &means, &vars, mask)?, &a, &pi, k, t_n)?;
    let gamma: Vec<f64> = fb.alpha.iter().zip(&fb.beta).map(|(&p, &q)| p * q).collect();
    Ok(Em { means, vars, a, pi, gamma, ll: fb.ll, iterations, converged })
}

type EmOut = (Vec<f64>, Vec<f64>, Vec<Vec<f64>>, Vec<f64>, Vec<Vec<f64>>, f64, i64, bool);

/// regimes._em(x, mask, means, vars, A, pi, floor, max_iter, tol)
///   -> (means, vars, A, pi, gamma rows, ll, iterations, converged)
#[pyfunction]
#[allow(clippy::too_many_arguments)]
fn hmm_em(py: Python<'_>, x: Vec<f64>, mask: Vec<i64>, means: Vec<f64>, vars: Vec<f64>, a: Vec<Vec<f64>>,
          pi: Vec<f64>, floor: f64, max_iter: i64, tol: f64) -> PyResult<EmOut> {
    let k = means.len();
    let t_n = x.len();
    if k == 0 || vars.len() != k || pi.len() != k || a.len() != k || a.iter().any(|r| r.len() != k) {
        return Err(KernelError::Shape("means, vars, A and pi must agree on K").into());
    }
    if t_n < 2 || mask.len() != t_n {
        return Err(KernelError::Shape("x needs at least 2 points and a mask of the same length").into());
    }
    let flat_a: Vec<f64> = a.into_iter().flatten().collect();
    let r = py.detach(move || em(&x, &mask, means, vars, flat_a, pi, floor, max_iter, tol))?;
    let rows = |v: &[f64]| v.chunks(k).map(|c| c.to_vec()).collect::<Vec<_>>();
    Ok((r.means, r.vars, rows(&r.a), r.pi, rows(&r.gamma), r.ll, r.iterations, r.converged))
}

// ------------------------------------------------------------------ module

#[pymodule]
mod _pbbnative {
    #[pymodule_export]
    use super::{hmm_em, hmm_kmeans, GarchSeries};

    #[pymodule_init]
    fn init(m: &pyo3::Bound<'_, pyo3::types::PyModule>) -> pyo3::PyResult<()> {
        use pyo3::types::PyModuleMethods;
        m.add("ABI_VERSION", super::ABI_VERSION)?;
        m.add("__version__", env!("CARGO_PKG_VERSION"))?;
        Ok(())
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
    fn garch_nll_guards_vanishing_variance() {
        assert_eq!(garch_nll(&[1.0, 2.0], 0.0, 0.0, 0.0, 1.0), f64::INFINITY);
    }
}
