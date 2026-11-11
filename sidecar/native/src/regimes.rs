//! Kernels of `personalbb_worker/regimes.py`.

use std::hint::black_box;

use pyo3::exceptions::{PyOverflowError, PyValueError};
use pyo3::prelude::*;
use pyo3::types::{PyFloat, PyInt, PyList, PyTuple};

use crate::pyfloat::{py_div, py_log, py_max, py_pow2, py_sqrt, py_sum, KernelError};

// ------------------------------------------------------------------ Python semantics (this file only)
//
// The kernels added for N03 take Python objects and return None when an item is not an exact float / int (an int
// among floats, a bool, None, a subclass) or when a NaN reaches a sort (Python's timsort order for inconsistent keys
// is not twinned): the caller then runs the Python reference, which keeps Python's own types, results and errors.

fn exact_floats(obj: &Bound<'_, PyAny>) -> Option<Vec<f64>> {
    fn item(x: Bound<'_, PyAny>) -> Option<f64> {
        x.cast_exact::<PyFloat>().ok().map(|f| f.value())
    }
    if let Ok(l) = obj.cast_exact::<PyList>() {
        l.iter().map(item).collect()
    } else if let Ok(t) = obj.cast_exact::<PyTuple>() {
        t.iter().map(item).collect()
    } else {
        None
    }
}

fn exact_ints(obj: &Bound<'_, PyAny>) -> Option<Vec<i64>> {
    fn item(x: Bound<'_, PyAny>) -> Option<i64> {
        x.cast_exact::<PyInt>().ok().and_then(|i| i.extract::<i64>().ok())
    }
    if let Ok(l) = obj.cast_exact::<PyList>() {
        l.iter().map(item).collect()
    } else if let Ok(t) = obj.cast_exact::<PyTuple>() {
        t.iter().map(item).collect()
    } else {
        None
    }
}

/// A K×K list of lists of floats, row-major, or None.
fn exact_matrix(obj: &Bound<'_, PyAny>, k: usize) -> Option<Vec<f64>> {
    let rows = obj.cast_exact::<PyList>().ok()?;
    if rows.len() != k {
        return None;
    }
    let mut out = Vec::with_capacity(k * k);
    for r in rows.iter() {
        let v = exact_floats(&r)?;
        if v.len() != k {
            return None;
        }
        out.extend(v);
    }
    Some(out)
}

fn exact_float(obj: &Bound<'_, PyAny>) -> Option<f64> {
    obj.cast_exact::<PyFloat>().ok().map(|f| f.value())
}

fn exact_int(obj: &Bound<'_, PyAny>) -> Option<i64> {
    obj.cast_exact::<PyInt>().ok().and_then(|i| i.extract::<i64>().ok())
}

/// Python `x ** 2` on a float, with CPython's OverflowError when a finite base overflows.
#[inline]
fn pow2(x: f64) -> PyResult<f64> {
    let y = py_pow2(x);
    if y.is_infinite() && x.is_finite() {
        return Err(PyOverflowError::new_err("(34, 'Result too large')"));
    }
    Ok(y)
}

/// sorted(xs) for NaN-free floats (stable, like Python's).
fn sorted_no_nan(xs: &mut [f64]) {
    xs.sort_by(|a, b| a.partial_cmp(b).expect("no NaN"));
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

// ------------------------------------------------------------------ HMM: data guards and start (N03)

/// Twin of `regimes._prepare(x)` (clip at median ± clip_mads·1.4826·MAD of the non-zero returns; mask 0 on exact
/// zeros). Ok(None) when x holds a NaN.
fn prepare(x: &[f64], clip_mads: f64) -> PyResult<Option<(Vec<f64>, Vec<i64>)>> {
    let mask: Vec<i64> = x.iter().map(|&v| if v == 0.0 { 0 } else { 1 }).collect();
    if x.iter().any(|v| v.is_nan()) {
        return Ok(None);
    }
    let mut nz: Vec<f64> = x.iter().copied().filter(|&v| v != 0.0).collect();
    if nz.is_empty() {
        return Ok(Some((x.to_vec(), mask)));
    }
    sorted_no_nan(&mut nz);
    let median = |a: &[f64]| {
        let n = a.len();
        if n % 2 == 1 { a[n / 2] } else { 0.5 * (a[n / 2 - 1] + a[n / 2]) }
    };
    let med = median(&nz);
    let mut dev: Vec<f64> = nz.iter().map(|&v| (v - med).abs()).collect();
    if dev.iter().any(|v| v.is_nan()) {
        return Ok(None);
    }
    sorted_no_nan(&mut dev);
    let mut sc = 1.4826 * median(&dev);
    if sc <= 0.0 {
        let len = nz.len() as f64;
        let m = py_sum(nz.iter().copied()) / len;
        let mut sq = Vec::with_capacity(nz.len());
        for &v in &nz {
            sq.push(pow2(v - m)?);
        }
        sc = py_sqrt(py_sum(sq) / len)?;
    }
    if sc <= 0.0 {
        return Ok(Some((x.to_vec(), mask)));
    }
    let (lo, hi) = (med - clip_mads * sc, med + clip_mads * sc);
    let clipped = x
        .iter()
        .map(|&v| {
            if v == 0.0 {
                return v;
            }
            let a = if lo > v { lo } else { v }; // max(v, lo)
            if hi < a { hi } else { a } // min(·, hi)
        })
        .collect();
    Ok(Some((clipped, mask)))
}

/// Twin of `regimes._observed_var(x, mask, n_obs)` for n_obs ≥ 1; None when `** 2` overflows (fit then computes
/// it in Python, which raises at the same point of its own checks).
fn observed_var(x: &[f64], mask: &[i64], n_obs: i64) -> Option<f64> {
    if n_obs < 1 {
        return None;
    }
    let obs: Vec<f64> = x.iter().zip(mask).filter(|(_, &o)| o != 0).map(|(&v, _)| v).collect();
    let n = n_obs as f64;
    let mu0 = py_sum(obs.iter().copied()) / n;
    let mut sq = Vec::with_capacity(obs.len());
    for &v in &obs {
        sq.push(pow2(v - mu0).ok()?);
    }
    Some(py_sum(sq) / n)
}

/// Twin of `regimes._rolling(x, w)` (w ≥ 1).
fn rolling(x: &[f64], w: usize) -> (Vec<f64>, Vec<f64>) {
    let mut means = Vec::with_capacity(x.len());
    let mut sds = Vec::with_capacity(x.len());
    let (mut s, mut s2) = (0.0f64, 0.0f64);
    for (t, &v) in x.iter().enumerate() {
        s += v;
        s2 += v * v;
        if t >= w {
            let o = x[t - w];
            s -= o;
            s2 -= o * o;
        }
        let n = (t + 1).min(w) as f64;
        let m = s / n;
        means.push(m);
        sds.push(py_max(s2 / n - m * m, 0.0).sqrt()); // math.sqrt: NaN passes, never negative after max
    }
    (means, sds)
}

/// The z-score `z(v)` inside `regimes._kmeans_start` (v non-empty).
fn zscore(v: &[f64]) -> PyResult<Vec<f64>> {
    let len = v.len() as f64;
    let mu = py_sum(v.iter().copied()) / len;
    let mut sq = Vec::with_capacity(v.len());
    for &a in v {
        sq.push(pow2(a - mu)?);
    }
    let mut sd = (py_sum(sq) / len).sqrt();
    if sd == 0.0 {
        sd = 1.0; // `or 1.0`
    }
    Ok(v.iter().map(|&a| (a - mu) / sd).collect())
}

type KmStart = (Vec<f64>, Vec<f64>, Vec<[f64; 2]>);

/// Twin of `regimes._kmeans_start(x, k, window)` (x non-empty, window ≥ 1): (f1, f2, centroids). Ok(None) when f2
/// holds a NaN (sort key).
fn kmeans_start(x: &[f64], k: i64, w: usize) -> PyResult<Option<KmStart>> {
    let t_n = x.len();
    let (m, s) = rolling(x, w);
    let f1 = zscore(&m)?;
    let f2 = zscore(&s)?;
    if f2.iter().any(|v| v.is_nan()) {
        return Ok(None);
    }
    // sorted(range(T), key=lambda t: (f2[t], t)): a stable sort by f2 of the ascending indices
    let mut order: Vec<usize> = (0..t_n).collect();
    order.sort_by(|&a, &b| f2[a].partial_cmp(&f2[b]).expect("no NaN"));
    let kk = k.max(1) as usize;
    let mut cents = Vec::with_capacity(k.max(0) as usize);
    for g in 0..k.max(0) as usize {
        let (lo, hi) = (g * t_n / kk, (g + 1) * t_n / kk);
        let idx = if lo < hi { &order[lo..hi] } else { &order[t_n - 1..] };
        let len = idx.len() as f64;
        cents.push([py_sum(idx.iter().map(|&i| f1[i])) / len, py_sum(idx.iter().map(|&i| f2[i])) / len]);
    }
    Ok(Some((f1, f2, cents)))
}

type Params = (Vec<f64>, Vec<f64>, Vec<Vec<f64>>, Vec<f64>);

/// Twin of `regimes._init_params(x, k, lab, floor)` (x non-empty, k ≥ 1, labels in 0..k, len(lab) = len(x)).
fn init_params(x: &[f64], k: usize, lab: &[i64], floor: f64) -> PyResult<Params> {
    let n = x.len() as f64;
    let tot_m = py_sum(x.iter().copied()) / n;
    let mut sq = Vec::with_capacity(x.len());
    for &v in x {
        sq.push(pow2(v - tot_m)?);
    }
    let tot_v = py_sum(sq) / n;
    let mut means = Vec::with_capacity(k);
    let mut vars = Vec::with_capacity(k);
    for j in 0..k {
        let v: Vec<f64> = x.iter().zip(lab).filter(|(_, &l)| l == j as i64).map(|(&a, _)| a).collect();
        if v.len() < 2 {
            means.push(tot_m + (j as f64 - ((k - 1) as f64) / 2.0) * py_sqrt(tot_v)? * 0.1);
            vars.push(tot_v);
            continue;
        }
        let len = v.len() as f64;
        let mu = py_sum(v.iter().copied()) / len;
        let mut sq = Vec::with_capacity(v.len());
        for &a in &v {
            sq.push(pow2(a - mu)?);
        }
        means.push(mu);
        vars.push(py_max(py_sum(sq) / len, floor));
    }
    let mut cnt = vec![vec![1.0f64; k]; k];
    for w in lab.windows(2) {
        cnt[w[0] as usize][w[1] as usize] += 1.0;
    }
    let a = cnt
        .iter()
        .map(|row| {
            let s = py_sum(row.iter().copied());
            row.iter().map(|&c| c / s).collect()
        })
        .collect();
    Ok((means, vars, a, vec![1.0 / (k as f64); k]))
}

/// Twin of `regimes.viterbi(x, means, vars_, A, pi, mask)` (T ≥ 1, K ≥ 1, shapes agree). `a` is row-major K×K.
fn viterbi(x: &[f64], means: &[f64], vars: &[f64], a: &[f64], pi: &[f64], mask: Option<&[i64]>)
           -> PyResult<Vec<i64>> {
    let k = means.len();
    let t_n = x.len();
    let log_2pi = black_box(2.0 * std::f64::consts::PI).ln();
    let mut la = Vec::with_capacity(k * k);
    for &v in a {
        la.push(py_log(py_max(v, 1e-300))?);
    }
    let mut lc = Vec::with_capacity(k);
    for &v in vars {
        lc.push(-0.5 * (log_2pi + py_log(v)?));
    }
    let mut iv = Vec::with_capacity(k);
    for &v in vars {
        iv.push(py_div(0.5, v)?);
    }
    let le = |t: usize, e: &mut [f64]| -> PyResult<()> {
        if let Some(m) = mask {
            if m[t] == 0 {
                e.fill(0.0);
                return Ok(());
            }
        }
        let xt = x[t];
        for j in 0..k {
            e[j] = lc[j] - pow2(xt - means[j])? * iv[j];
        }
        Ok(())
    };
    let mut e = vec![0.0f64; k];
    le(0, &mut e)?;
    let mut d = Vec::with_capacity(k);
    for j in 0..k {
        d.push(py_log(py_max(pi[j], 1e-300))? + e[j]);
    }
    let mut back = vec![0usize; t_n.saturating_sub(1) * k];
    let mut nd = vec![0.0f64; k];
    for t in 1..t_n {
        le(t, &mut e)?;
        let bp = &mut back[(t - 1) * k..t * k];
        for j in 0..k {
            let (mut best_i, mut best) = (0usize, d[0] + la[j]);
            for i in 1..k {
                let v = d[i] + la[i * k + j];
                if v > best {
                    best_i = i;
                    best = v;
                }
            }
            bp[j] = best_i;
            nd[j] = best + e[j];
        }
        std::mem::swap(&mut d, &mut nd);
    }
    // max(range(K), key=d): the first index unless a later value is greater
    let mut s = 0usize;
    for j in 1..k {
        if d[j] > d[s] {
            s = j;
        }
    }
    let mut path = vec![0i64; t_n];
    path[t_n - 1] = s as i64;
    for t in (1..t_n).rev() {
        s = back[(t - 1) * k + s];
        path[t - 1] = s as i64;
    }
    Ok(path)
}

/// The numbers of `regimes.segments(path, dates, closes)`: (start, end, state, periods, return) per run.
fn segments(path: &[i64], closes: &[f64]) -> Result<Vec<(i64, i64, i64, i64, f64)>, KernelError> {
    let mut out = Vec::new();
    let mut start = 0usize;
    for t in 1..=path.len() {
        if t == path.len() || path[t] != path[start] {
            let ret = py_div(closes[t], closes[start])? - 1.0;
            out.push((start as i64, t as i64, path[start], (t - start) as i64, ret));
            start = t;
        }
    }
    Ok(out)
}

// ------------------------------------------------------------------ exported functions (N03)

type PrepOut = (Vec<f64>, Vec<i64>, i64, Option<f64>);

/// regimes._prepare(x) with clip_mads = CLIP_MADS, plus the start of fit: (x_fit, mask, n_obs, observed variance or
/// None). None for non-float input or a NaN (run the Python twin).
#[pyfunction]
fn regimes_prepare(py: Python<'_>, x: &Bound<'_, PyAny>, clip_mads: f64) -> PyResult<Option<PrepOut>> {
    let Some(x) = exact_floats(x) else { return Ok(None) };
    py.detach(|| {
        let Some((xf, mask)) = prepare(&x, clip_mads)? else { return Ok(None) };
        let n_obs: i64 = mask.iter().sum();
        let tv = observed_var(&xf, &mask, n_obs);
        Ok(Some((xf, mask, n_obs, tv)))
    })
}

/// regimes._rolling(x, w) (parity only: kmeans_init runs it inside regimes_kmeans_start). None for non-float input
/// or w not an int ≥ 1.
#[pyfunction]
fn regimes_rolling(x: &Bound<'_, PyAny>, w: &Bound<'_, PyAny>) -> Option<(Vec<f64>, Vec<f64>)> {
    let (Some(x), Some(w)) = (exact_floats(x), exact_int(w)) else { return None };
    if w < 1 {
        return None;
    }
    Some(rolling(&x, w as usize))
}

/// regimes._kmeans_start(x, k, window) -> (f1, f2, centroids), or None (non-float input, empty x, window not an
/// int ≥ 1, a NaN in the sort key: run the Python twin).
#[pyfunction]
fn regimes_kmeans_start(py: Python<'_>, x: &Bound<'_, PyAny>, k: &Bound<'_, PyAny>, window: &Bound<'_, PyAny>)
                        -> PyResult<Option<KmStart>> {
    let (Some(x), Some(k), Some(w)) = (exact_floats(x), exact_int(k), exact_int(window)) else { return Ok(None) };
    if x.is_empty() || w < 1 || k > 1_000_000 {
        return Ok(None);
    }
    py.detach(|| kmeans_start(&x, k, w as usize))
}

/// regimes._init_params(x, k, lab, floor) -> (means, vars, A, pi), or None (non-float x / floor, non-int labels,
/// labels outside 0..k, lengths that differ, k < 1, empty x: run the Python twin).
#[pyfunction]
fn regimes_init_params(py: Python<'_>, x: &Bound<'_, PyAny>, k: &Bound<'_, PyAny>, lab: &Bound<'_, PyAny>,
                       floor: &Bound<'_, PyAny>) -> PyResult<Option<Params>> {
    let (Some(x), Some(k), Some(lab), Some(floor)) =
        (exact_floats(x), exact_int(k), exact_ints(lab), exact_float(floor)) else { return Ok(None) };
    if x.is_empty() || k < 1 || k > 1_000_000 || lab.len() != x.len() || lab.iter().any(|&l| l < 0 || l >= k) {
        return Ok(None);
    }
    py.detach(|| init_params(&x, k as usize, &lab, floor)).map(Some)
}

/// regimes.viterbi(x, means, vars_, A, pi, mask) -> path, or None (non-float / non-int items, shapes that disagree,
/// T = 0 or K = 0: run the Python twin).
#[pyfunction]
#[pyo3(signature = (x, means, vars, a, pi, mask=None))]
fn regimes_viterbi(py: Python<'_>, x: &Bound<'_, PyAny>, means: &Bound<'_, PyAny>, vars: &Bound<'_, PyAny>,
                   a: &Bound<'_, PyAny>, pi: &Bound<'_, PyAny>, mask: Option<&Bound<'_, PyAny>>)
                   -> PyResult<Option<Vec<i64>>> {
    let (Some(x), Some(means), Some(vars), Some(pi)) =
        (exact_floats(x), exact_floats(means), exact_floats(vars), exact_floats(pi)) else { return Ok(None) };
    let k = means.len();
    let Some(a) = exact_matrix(a, k) else { return Ok(None) };
    let mask = match mask {
        Some(m) if !m.is_none() => match exact_ints(m) {
            Some(v) if v.len() == x.len() => Some(v),
            _ => return Ok(None),
        },
        _ => None,
    };
    if x.is_empty() || k == 0 || vars.len() != k || pi.len() != k {
        return Ok(None);
    }
    py.detach(|| viterbi(&x, &means, &vars, &a, &pi, mask.as_deref())).map(Some)
}

/// The numbers of regimes.segments(path, dates, closes): (start, end, state, periods, return) rows, or None
/// (non-int path, non-float closes, len(closes) ≠ len(path) + 1).
#[pyfunction]
fn regimes_segments(path: &Bound<'_, PyAny>, closes: &Bound<'_, PyAny>)
                    -> PyResult<Option<Vec<(i64, i64, i64, i64, f64)>>> {
    let (Some(path), Some(closes)) = (exact_ints(path), exact_floats(closes)) else { return Ok(None) };
    if closes.len() != path.len() + 1 {
        return Ok(None);
    }
    Ok(Some(segments(&path, &closes)?))
}

type SummaryOut = (Vec<i64>, Vec<f64>, Vec<f64>, Vec<Vec<f64>>, Vec<Vec<i64>>, Vec<f64>);

/// Twin of `regimes._summary(path, order, gamma)`; `gamma` row-major T×K, `order` a permutation of 0..K, path in 0..K.
fn summary(path: &[i64], order: &[usize], gamma: &[f64]) -> SummaryOut {
    let (t_n, k) = (path.len(), order.len());
    let mut new_id = vec![0i64; k];
    for (n, &old) in order.iter().enumerate() {
        new_id[old] = n as i64;
    }
    let path: Vec<i64> = path.iter().map(|&s| new_id[s as usize]).collect();
    let tf = t_n as f64;
    let shares = (0..k).map(|n| path.iter().filter(|&&s| s == n as i64).count() as f64 / tf).collect();
    let share_prob = order.iter().map(|&j| py_sum((0..t_n).map(|t| gamma[t * k + j])) / tf).collect();
    let rows: Vec<Vec<f64>> = (0..t_n).map(|t| order.iter().map(|&j| gamma[t * k + j]).collect()).collect();
    let mut counts = vec![vec![0i64; k]; k];
    for w in path.windows(2) {
        counts[w[0] as usize][w[1] as usize] += 1;
    }
    let gpath = (0..t_n).map(|t| rows[t][path[t] as usize]).collect();
    (path, shares, share_prob, rows, counts, gpath)
}

/// regimes._summary(path, order, gamma) -> (path, shares, share_prob, gamma rows, counts, γ on the path), or None
/// (non-int path / order, order not a permutation of 0..K, a path state outside it, gamma not T rows of K floats,
/// T = 0: run the Python twin).
#[pyfunction]
fn regimes_summary(path: &Bound<'_, PyAny>, order: &Bound<'_, PyAny>, gamma: &Bound<'_, PyAny>)
                   -> Option<SummaryOut> {
    let (path, order) = (exact_ints(path)?, exact_ints(order)?);
    let k = order.len();
    let mut seen = vec![false; k];
    for &o in &order {
        if o < 0 || o as usize >= k || seen[o as usize] {
            return None;
        }
        seen[o as usize] = true;
    }
    if path.is_empty() || path.iter().any(|&s| s < 0 || s as usize >= k) {
        return None;
    }
    let rows = gamma.cast_exact::<PyList>().ok()?;
    if rows.len() != path.len() {
        return None;
    }
    let mut g = Vec::with_capacity(rows.len() * k);
    for r in rows.iter() {
        let v = exact_floats(&r)?;
        if v.len() != k {
            return None;
        }
        g.extend(v);
    }
    let order: Vec<usize> = order.iter().map(|&o| o as usize).collect();
    Some(summary(&path, &order, &g))
}

/// regimes.dur_hist(lengths) counts for the given (lo, hi or None) bins (parity only: a few dozen items).
#[pyfunction]
fn regimes_dur_hist(lengths: Vec<i64>, bins: Vec<(i64, Option<i64>)>) -> Vec<i64> {
    bins.iter()
        .map(|&(lo, hi)| lengths.iter().filter(|&&d| d >= lo && hi.is_none_or(|h| d <= h)).count() as i64)
        .collect()
}

/// Adds this file's kernels to the extension module.
pub(crate) fn register(m: &Bound<'_, PyModule>) -> PyResult<()> {
    m.add_function(wrap_pyfunction!(hmm_kmeans, m)?)?;
    m.add_function(wrap_pyfunction!(hmm_em, m)?)?;
    m.add_function(wrap_pyfunction!(regimes_prepare, m)?)?;
    m.add_function(wrap_pyfunction!(regimes_rolling, m)?)?;
    m.add_function(wrap_pyfunction!(regimes_kmeans_start, m)?)?;
    m.add_function(wrap_pyfunction!(regimes_init_params, m)?)?;
    m.add_function(wrap_pyfunction!(regimes_viterbi, m)?)?;
    m.add_function(wrap_pyfunction!(regimes_segments, m)?)?;
    m.add_function(wrap_pyfunction!(regimes_dur_hist, m)?)?;
    m.add_function(wrap_pyfunction!(regimes_summary, m)?)?;
    Ok(())
}
