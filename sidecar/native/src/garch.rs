//! Kernels of `personalbb_worker/garch.py`.
//!
//! Each `#[pyfunction]` names its Python twin. Kernels that take a list return None when an item is not an exact
//! Python float (an int, a bool, None, a subclass) or when a NaN reaches a sort, whose order Python's timsort decides
//! for inconsistent keys: the caller then runs the Python reference, so types, results and errors stay Python's.

use std::hint::black_box;

use pyo3::exceptions::{PyIndexError, PyOverflowError, PyValueError, PyZeroDivisionError};
use pyo3::prelude::*;
use pyo3::types::{PyFloat, PyInt, PyList, PyString, PyTuple};

use crate::pyfloat::{py_div, py_log, py_pow2, py_sqrt, py_sum, KernelError};

const ANN: f64 = 252.0;
const RV_WINDOW: usize = 21;
const HIST_BINS: usize = 30;
const RIDGE_BINS: usize = 40;
const PMAX: f64 = 0.9999;

// ------------------------------------------------------------------ Python semantics (this file only)

/// The items of a list or tuple when every one is an exact Python float; None otherwise (see the file docs).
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

/// Python `iv ** iw` on floats (CPython `float_pow`, real results only: a negative base with a fractional exponent
/// is refused, it gives a complex in Python).
fn py_pow(iv: f64, iw: f64) -> PyResult<f64> {
    let is_odd = |w: f64| w.is_finite() && (w % 2.0).abs() == 1.0;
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
        return Ok(if a == 1.0 { 1.0 } else if (iw > 0.0) == (a > 1.0) { iw.abs() } else { 0.0 });
    }
    if iv.is_infinite() {
        let odd = is_odd(iw);
        return Ok(if iw > 0.0 { if odd { iv } else { iv.abs() } } else if odd { 0.0f64.copysign(iv) } else { 0.0 });
    }
    if iv == 0.0 {
        if iw < 0.0 {
            return Err(PyZeroDivisionError::new_err("0.0 cannot be raised to a negative power"));
        }
        return Ok(if is_odd(iw) { iv } else { 0.0 });
    }
    let mut base = iv;
    let mut negate = false;
    if iv < 0.0 {
        if iw != iw.floor() {
            return Err(PyValueError::new_err("negative number cannot be raised to a fractional power"));
        }
        base = -iv;
        negate = is_odd(iw);
    }
    if base == 1.0 {
        return Ok(if negate { -1.0 } else { 1.0 });
    }
    let mut ix = black_box(base).powf(black_box(iw));
    if ix.is_infinite() {
        return Err(PyOverflowError::new_err("(34, 'Result too large')"));
    }
    if negate {
        ix = -ix;
    }
    Ok(ix)
}

/// Python `int(x)` of a float, clamped by the caller: the errors of int(nan) / int(inf).
#[inline]
fn int_of(x: f64) -> PyResult<f64> {
    if x.is_nan() {
        return Err(PyValueError::new_err("cannot convert float NaN to integer"));
    }
    if x.is_infinite() {
        return Err(PyOverflowError::new_err("cannot convert float infinity to integer"));
    }
    Ok(x.trunc())
}

/// `max(x, 0)` as Python evaluates it (x unless 0 > x; the int 0 then gives the same sqrt as 0.0).
#[inline]
fn max0(x: f64) -> f64 {
    if 0.0 > x { 0.0 } else { x }
}

// ------------------------------------------------------------------ GARCH(1,1) likelihood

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

// ------------------------------------------------------------------ GARCH(1,1) search (garch._search)

type P3 = [f64; 3];

/// Twin of `garch._sig`.
#[inline]
fn sig(x: f64) -> f64 {
    if x > -700.0 { 1.0 / (1.0 + (-x).exp()) } else { 0.0 }
}

/// Twin of `garch._logit`.
#[inline]
fn logit(p: f64) -> Result<f64, KernelError> {
    py_log(py_div(p, 1.0 - p)?)
}

/// Twin of `garch._unpack`: min(700.0, t) keeps 700.0 unless t < 700.0, max(-700.0, ·) keeps -700.0 unless above.
#[inline]
fn unpack(th: &P3) -> (f64, f64, f64) {
    let lo = if th[0] < 700.0 { th[0] } else { 700.0 };
    let cl = if lo > -700.0 { lo } else { -700.0 };
    let omega = cl.exp();
    let (p, s) = (PMAX * sig(th[1]), sig(th[2]));
    (omega, p * s, p * (1.0 - s))
}

/// A NaN met a sort: hand the whole search back to Python.
struct Bail;

/// Twin of `garch.nelder_mead(f, x0, step)` for n = 3 with f = nll ∘ _unpack (max_iter 600, xtol 1e-6,
/// ftol 1e-9): same simplex operations, comparisons, stable sort and stopping tests.
fn nelder_mead(f: &dyn Fn(&P3) -> f64, x0: P3, step: f64) -> Result<(P3, f64, i64), Bail> {
    const N: usize = 3;
    const MAX_ITER: i64 = 600;
    const XTOL: f64 = 1e-6;
    const FTOL: f64 = 1e-9;
    let mut pts = [[0.0f64; N]; N + 1];
    pts[0] = x0;
    for i in 0..N {
        for j in 0..N {
            pts[i + 1][j] = x0[j] + if j == i { step } else { 0.0 };
        }
    }
    let mut vals = [0.0f64; N + 1];
    for k in 0..=N {
        vals[k] = f(&pts[k]);
    }
    let mut it = 0i64;
    for iter in 1..=MAX_ITER {
        it = iter;
        if vals.iter().any(|v| v.is_nan()) {
            return Err(Bail);
        }
        // sorted(range(n + 1), key=vals): stable insertion sort on `<`
        let mut order = [0usize, 1, 2, 3];
        for i in 1..=N {
            let mut j = i;
            while j > 0 && vals[order[j]] < vals[order[j - 1]] {
                order.swap(j, j - 1);
                j -= 1;
            }
        }
        pts = order.map(|i| pts[i]);
        vals = order.map(|i| vals[i]);
        if (vals[N] - vals[0]).abs() <= FTOL * (1.0 + vals[0].abs()) {
            // max(...) over i = 1..n, j = 0..n-1: the first item unless a later one is greater
            let mut m = (pts[1][0] - pts[0][0]).abs();
            for i in 1..=N {
                for j in 0..N {
                    let v = (pts[i][j] - pts[0][j]).abs();
                    if v > m {
                        m = v;
                    }
                }
            }
            if m <= XTOL {
                break;
            }
        }
        let mut c = [0.0f64; N];
        for j in 0..N {
            c[j] = py_sum(pts[..N].iter().map(|p| p[j])) / (N as f64);
        }
        let worst = pts[N];
        let xr: P3 = std::array::from_fn(|j| c[j] + (c[j] - worst[j]));
        let fr = f(&xr);
        if fr < vals[0] {
            let xe: P3 = std::array::from_fn(|j| c[j] + 2.0 * (c[j] - worst[j]));
            let fe = f(&xe);
            if fe < fr {
                pts[N] = xe;
                vals[N] = fe;
            } else {
                pts[N] = xr;
                vals[N] = fr;
            }
        } else if fr < vals[N - 1] {
            pts[N] = xr;
            vals[N] = fr;
        } else {
            let outside = fr < vals[N];
            let coef = if outside { 0.5 } else { -0.5 };
            let base = if outside { xr } else { worst };
            let xc: P3 = std::array::from_fn(|j| c[j] + coef * (base[j] - c[j]));
            let fc = f(&xc);
            if fc < (if outside { fr } else { vals[N] }) {
                pts[N] = xc;
                vals[N] = fc;
            } else {
                for i in 1..=N {
                    let p0 = pts[0];
                    let pi = pts[i];
                    pts[i] = std::array::from_fn(|j| p0[j] + 0.5 * (pi[j] - p0[j]));
                    vals[i] = f(&pts[i]);
                }
            }
        }
    }
    // min(range(n + 1), key=vals): the first index unless a later value is smaller
    let mut best = 0usize;
    for i in 1..=N {
        if vals[i] < vals[best] {
            best = i;
        }
    }
    Ok((pts[best], vals[best], it))
}

/// Python tuple `a < b` on floats: the first position where the items differ decides.
fn tuple_lt(a: &[f64; 4], b: &[f64; 4]) -> bool {
    for i in 0..4 {
        if a[i] != b[i] {
            return a[i] < b[i];
        }
    }
    false
}

type SearchOut = ((f64, f64, f64, f64), Vec<f64>, f64, i64);

/// Twin of `garch._search(e2, var)`. Ok(None) when a NaN reached a sort.
fn search(e2: &[f64], var: f64) -> Result<Option<SearchOut>, KernelError> {
    let obj = |w: f64, a: f64, b: f64| garch_nll(e2, w, a, b, var);
    let mut s0: Option<[f64; 4]> = None;
    for p in [0.90, 0.95, 0.98, 0.995] {
        for a in [0.03, 0.06, 0.10, 0.15] {
            if a < p {
                let w = var * (1.0 - p);
                let cand = [obj(w, a, p - a), w, a, p - a];
                s0 = match s0 {
                    Some(cur) if !tuple_lt(&cand, &cur) => Some(cur),
                    _ => Some(cand),
                };
            }
        }
    }
    let s0 = s0.expect("16 starts");
    let f = |th: &P3| {
        let (w, a, b) = unpack(th);
        obj(w, a, b)
    };
    let th0 = [py_log(s0[1])?, logit(py_div(s0[2] + s0[3], PMAX)?)?, logit(py_div(s0[2], s0[2] + s0[3])?)?];
    let Ok((mut x, mut fx, mut iters)) = nelder_mead(&f, th0, 0.5) else { return Ok(None) };
    let Ok((x2, fx2, it2)) = nelder_mead(&f, x, 0.2) else { return Ok(None) };
    if fx2 < fx {
        x = x2;
        fx = fx2;
    }
    iters += it2;
    Ok(Some(((s0[0], s0[1], s0[2], s0[3]), x.to_vec(), fx, iters)))
}

/// Squared residuals held on the Rust side: `nll` for one likelihood, `fit` for the whole start grid and both
/// Nelder–Mead passes of garch.fit in one call. Both release the GIL while they run.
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

    /// garch._search(e2, var) on the stored e2 -> (best start (nll, ω, α, β), θ, nll(θ), iterations), or None when a
    /// NaN reached a sort (garch.fit then runs the Python search).
    fn fit(&self, py: Python<'_>, var: f64) -> PyResult<Option<SearchOut>> {
        let e2 = &self.e2;
        Ok(py.detach(|| search(e2, var))?)
    }
}

// ------------------------------------------------------------------ filters and summaries

/// Twin of `garch.filter_next`.
fn filter_next(returns: &[f64], mu: f64, omega: f64, alpha: f64, beta: f64, h0: f64) -> PyResult<Vec<f64>> {
    let mut out = Vec::with_capacity(returns.len());
    let mut h = h0;
    for &r in returns {
        let x = pow2(r - mu)?;
        h = omega + alpha * x + beta * h;
        out.push(h);
    }
    Ok(out)
}

/// Twin of `garch.realised` (window ≥ 2).
fn realised(returns: &[f64], window: usize) -> Vec<Option<f64>> {
    let mut out = Vec::with_capacity(returns.len());
    let (mut s, mut s2) = (0.0f64, 0.0f64);
    let w = window as f64;
    for (i, &r) in returns.iter().enumerate() {
        s += r;
        s2 += r * r;
        if i >= window {
            let old = returns[i - window];
            s -= old;
            s2 -= old * old;
        }
        if i + 1 >= window {
            let v = (s2 - s * s / w) / (w - 1.0);
            out.push(Some((max0(v) * ANN).sqrt() * 100.0));
        } else {
            out.push(None);
        }
    }
    out
}

/// Twin of `garch.histogram` (bins ≥ 1).
fn histogram(xs: &[f64], lo: f64, hi: f64, bins: usize) -> PyResult<Vec<i64>> {
    let mut w = (hi - lo) / (bins as f64);
    if w == 0.0 {
        w = 1.0;
    }
    let mut out = vec![0i64; bins];
    let top = (bins - 1) as f64;
    for &x in xs {
        let q = int_of((x - lo) / w)?;
        let i = if q <= 0.0 { 0 } else if q >= top { bins - 1 } else { q as usize };
        out[i] += 1;
    }
    Ok(out)
}

/// Twin of `garch.quantile` on an ascending list (Python indexing: negative positions count from the end).
fn quantile(xs: &[f64], q: f64) -> PyResult<f64> {
    if xs.is_empty() {
        return Err(PyValueError::new_err("lista vazia"));
    }
    let n = xs.len() as i64;
    let pos = q * ((n - 1) as f64);
    let fl = pos.floor();
    if fl.is_nan() {
        return Err(PyValueError::new_err("cannot convert float NaN to integer"));
    }
    if fl.is_infinite() {
        return Err(PyOverflowError::new_err("cannot convert float infinity to integer"));
    }
    if fl.abs() > 9.0e15 {
        return Err(PyIndexError::new_err("list index out of range"));
    }
    let lo = fl as i64;
    let hi = (lo + 1).min(n - 1);
    let at = |i: i64| -> PyResult<f64> {
        let j = if i < 0 { i + n } else { i };
        if j < 0 || j >= n {
            return Err(PyIndexError::new_err("list index out of range"));
        }
        Ok(xs[j as usize])
    };
    let (a, b) = (at(lo)?, at(hi)?);
    Ok(a + (b - a) * (pos - lo as f64))
}

/// Twin of `garch.state_of`.
#[inline]
fn state_of(x: f64, q_lo: f64, q_hi: f64) -> i64 {
    if x < q_lo { 0 } else if x <= q_hi { 1 } else { 2 }
}

/// Twin of `garch.forecast` as (k, vol, avg) rows.
fn forecast(h1: f64, omega: f64, persistence: f64, horizon: i64) -> PyResult<Vec<(i64, f64, f64)>> {
    let lr = if persistence < 1.0 { Some(omega / (1.0 - persistence)) } else { None };
    let mut out = Vec::new();
    let mut acc = 0.0f64;
    for k in 1..=horizon {
        let hk = match lr {
            Some(lr) => lr + py_pow(persistence, (k - 1) as f64)? * (h1 - lr),
            None => h1 + ((k - 1) as f64) * omega,
        };
        acc += hk;
        out.push((k, (max0(hk) * ANN).sqrt() * 100.0, (max0(acc / (k as f64)) * ANN).sqrt() * 100.0));
    }
    Ok(out)
}

/// sorted(xs) for NaN-free floats (stable, like Python's).
fn sorted_no_nan(xs: &[f64]) -> Vec<f64> {
    let mut s = xs.to_vec();
    s.sort_by(|a, b| a.partial_cmp(b).expect("no NaN"));
    s
}

/// (share %, expected duration, mean spell, number of spells) per state.
type StateRow = (f64, Option<f64>, Option<f64>, i64);
type VolStateOut = (f64, f64, Vec<i64>, Vec<Vec<i64>>, Vec<Vec<Option<f64>>>, Vec<StateRow>, i64);

/// Twin of `garch._vol_state_core(vol, p_lo, p_hi)` (len(vol) ≥ 2, no NaN).
fn vol_state_core(vol: &[f64], p_lo: f64, p_hi: f64) -> PyResult<VolStateOut> {
    let srt = sorted_no_nan(vol);
    let (q_lo, q_hi) = (quantile(&srt, p_lo)?, quantile(&srt, p_hi)?);
    let st: Vec<i64> = vol.iter().map(|&x| state_of(x, q_lo, q_hi)).collect();
    let mut counts = vec![vec![0i64; 3]; 3];
    for w in st.windows(2) {
        counts[w[0] as usize][w[1] as usize] += 1;
    }
    let probs: Vec<Vec<Option<f64>>> = counts
        .iter()
        .map(|row| {
            let s: i64 = row.iter().sum();
            row.iter().map(|&c| if s != 0 { Some(c as f64 / s as f64) } else { None }).collect()
        })
        .collect();
    let mut spells: Vec<Vec<i64>> = vec![vec![], vec![], vec![]];
    let mut run = 1i64;
    for w in st.windows(2) {
        if w[0] == w[1] {
            run += 1;
        } else {
            spells[w[0] as usize].push(run);
            run = 1;
        }
    }
    spells[*st.last().expect("len ≥ 2") as usize].push(run);
    let n = st.len() as f64;
    let states = (0..3)
        .map(|i| {
            let pii = probs[i][i];
            let share = (st.iter().filter(|&&s| s == i as i64).count() as f64) / n * 100.0;
            let dur = match pii {
                Some(p) if p < 1.0 => Some(1.0 / (1.0 - p)),
                _ => None,
            };
            let sp = &spells[i];
            let mean = if sp.is_empty() { None } else { Some(sp.iter().sum::<i64>() as f64 / sp.len() as f64) };
            (share, dur, mean, sp.len() as i64)
        })
        .collect();
    Ok((q_lo, q_hi, st, counts, probs, states, run))
}

/// (year, n, mean, density) per calendar year.
type RidgeRow = (String, i64, f64, Vec<f64>);
/// ((vol, rv), (s_inf, pct, mean, lo, hi, max, median, h_last), (hist, edges, ridge edges, ridge rows)).
type AnalyseOut = ((Vec<f64>, Vec<Option<f64>>), (Option<f64>, f64, f64, f64, f64, f64, f64, f64),
                   (Vec<i64>, Vec<f64>, Vec<f64>, Vec<RidgeRow>));

/// Twin of `garch._analyse_core(rets, rdates, mu, omega, alpha, beta, h0, persistence)`; Ok(None) when the vol
/// series holds a NaN (sorted() decides then).
#[allow(clippy::too_many_arguments)]
fn analyse_core(rets: &[f64], years: &[String], mu: f64, omega: f64, alpha: f64, beta: f64, h0: f64,
                pers: f64) -> PyResult<Option<AnalyseOut>> {
    let hs = filter_next(rets, mu, omega, alpha, beta, h0)?;
    let mut vol = Vec::with_capacity(hs.len());
    for &h in &hs {
        vol.push(py_sqrt(h * ANN)? * 100.0);
    }
    let rv = realised(rets, RV_WINDOW);
    let s_inf = if pers < 1.0 { Some(py_sqrt(omega / (1.0 - pers) * ANN)? * 100.0) } else { None };
    if vol.is_empty() {
        return Err(PyIndexError::new_err("list index out of range"));
    }
    if vol.iter().any(|v| v.is_nan()) {
        return Ok(None);
    }
    let now = *vol.last().expect("non-empty");
    let srt = sorted_no_nan(&vol);
    let n = vol.len() as f64;
    let pct = (vol.iter().filter(|&&x| x <= now).count() as f64) / n * 100.0;
    let (lo, top) = (srt[0], srt[srt.len() - 1]);
    let mut hi = top;
    if hi - lo < 1e-9 {
        hi = lo + 1e-6;
    }
    let hist = histogram(&vol, lo, hi, HIST_BINS)?;
    let edges: Vec<f64> = (0..=HIST_BINS).map(|i| lo + (hi - lo) * (i as f64) / (HIST_BINS as f64)).collect();
    // years.setdefault(d[:4], []).append(x), then sorted(years)
    let mut groups: Vec<(&str, Vec<f64>)> = Vec::new();
    let mut index: std::collections::HashMap<&str, usize> = std::collections::HashMap::new();
    for (d, &x) in years.iter().zip(&vol) {
        let end = d.char_indices().nth(4).map_or(d.len(), |(i, _)| i);
        let y = &d[..end];
        let g = *index.entry(y).or_insert_with(|| {
            groups.push((y, Vec::new()));
            groups.len() - 1
        });
        groups[g].1.push(x);
    }
    groups.sort_by(|a, b| a.0.cmp(b.0));
    let rid_edges: Vec<f64> = (0..=RIDGE_BINS).map(|i| lo + (hi - lo) * (i as f64) / (RIDGE_BINS as f64)).collect();
    let mut ridge = Vec::with_capacity(groups.len());
    for (y, xs) in &groups {
        let c = histogram(xs, lo, hi, RIDGE_BINS)?;
        let len = xs.len() as f64;
        let mean = py_sum(xs.iter().copied()) / len;
        ridge.push((y.to_string(), xs.len() as i64, mean, c.iter().map(|&k| k as f64 / len).collect()));
    }
    let mean = py_sum(vol.iter().copied()) / n;
    let median = quantile(&srt, 0.5)?;
    let h_last = *hs.last().expect("non-empty");
    Ok(Some(((vol, rv), (s_inf, pct, mean, lo, hi, top, median, h_last), (hist, edges, rid_edges, ridge))))
}

// ------------------------------------------------------------------ exported functions

/// garch.filter_next(returns, mu, omega, alpha, beta, h0), or None (non-float input: run the Python twin).
#[pyfunction]
fn garch_filter_next(py: Python<'_>, returns: &Bound<'_, PyAny>, mu: &Bound<'_, PyAny>, omega: &Bound<'_, PyAny>,
                     alpha: &Bound<'_, PyAny>, beta: &Bound<'_, PyAny>, h0: &Bound<'_, PyAny>)
                     -> PyResult<Option<Vec<f64>>> {
    let (Some(r), Some(mu), Some(w), Some(a), Some(b), Some(h0)) =
        (exact_floats(returns), exact_float(mu), exact_float(omega), exact_float(alpha), exact_float(beta),
         exact_float(h0)) else { return Ok(None) };
    py.detach(|| filter_next(&r, mu, w, a, b, h0)).map(Some)
}

/// garch.realised(returns, window), or None (non-float input, window not an int ≥ 2: run the Python twin).
#[pyfunction]
fn garch_realised(py: Python<'_>, returns: &Bound<'_, PyAny>, window: &Bound<'_, PyAny>)
                  -> PyResult<Option<Vec<Option<f64>>>> {
    let (Some(r), Some(w)) = (exact_floats(returns), exact_int(window)) else { return Ok(None) };
    if w < 2 {
        return Ok(None);
    }
    Ok(Some(py.detach(|| realised(&r, w as usize))))
}

/// garch.histogram(xs, lo, hi, bins), or None (non-float input, bins not an int ≥ 1).
#[pyfunction]
fn garch_histogram(py: Python<'_>, xs: &Bound<'_, PyAny>, lo: &Bound<'_, PyAny>, hi: &Bound<'_, PyAny>,
                   bins: &Bound<'_, PyAny>) -> PyResult<Option<Vec<i64>>> {
    let (Some(xs), Some(lo), Some(hi), Some(bins)) =
        (exact_floats(xs), exact_float(lo), exact_float(hi), exact_int(bins)) else { return Ok(None) };
    if bins < 1 || bins > (1 << 32) {
        return Ok(None);
    }
    py.detach(|| histogram(&xs, lo, hi, bins as usize)).map(Some)
}

/// garch.quantile(sorted_xs, q) on floats (parity only: O(1) in Python, a list conversion here).
#[pyfunction]
fn garch_quantile(sorted_xs: Vec<f64>, q: f64) -> PyResult<f64> {
    quantile(&sorted_xs, q)
}

/// garch.half_life(persistence) (parity only: a scalar).
#[pyfunction]
fn garch_half_life(persistence: f64) -> Option<f64> {
    if !(0.0 < persistence && persistence < 1.0) {
        return None;
    }
    Some(black_box(0.5f64).ln() / persistence.ln())
}

/// garch.state_of(x, q_lo, q_hi) (parity only: a scalar).
#[pyfunction]
fn garch_state_of(x: f64, q_lo: f64, q_hi: f64) -> i64 {
    state_of(x, q_lo, q_hi)
}

/// garch.forecast(h1, omega, persistence, horizon) as (k, vol, avg) rows (parity only: 30 rows).
#[pyfunction]
fn garch_forecast(h1: f64, omega: f64, persistence: f64, horizon: i64) -> PyResult<Vec<(i64, f64, f64)>> {
    forecast(h1, omega, persistence, horizon)
}

/// garch._vol_state_core(vol, p_lo, p_hi), or None (non-float input or a NaN: run the Python twin). len(vol) ≥ 2.
#[pyfunction]
fn garch_vol_state_core(py: Python<'_>, vol: &Bound<'_, PyAny>, p_lo: f64, p_hi: f64) -> PyResult<Option<VolStateOut>> {
    let Some(v) = exact_floats(vol) else { return Ok(None) };
    if v.len() < 2 || v.iter().any(|x| x.is_nan()) {
        return Ok(None);
    }
    py.detach(|| vol_state_core(&v, p_lo, p_hi)).map(Some)
}

/// garch._analyse_core(rets, rdates, mu, omega, alpha, beta, h0, persistence), or None (non-float returns or
/// params, a non-str date, or a NaN in the vol series: run the Python twin).
#[pyfunction]
#[allow(clippy::too_many_arguments)]
fn garch_analyse_core(py: Python<'_>, rets: &Bound<'_, PyAny>, rdates: &Bound<'_, PyAny>, mu: &Bound<'_, PyAny>,
                      omega: &Bound<'_, PyAny>, alpha: &Bound<'_, PyAny>, beta: &Bound<'_, PyAny>,
                      h0: &Bound<'_, PyAny>, persistence: &Bound<'_, PyAny>) -> PyResult<Option<AnalyseOut>> {
    let (Some(r), Some(mu), Some(w), Some(a), Some(b), Some(h0), Some(pers)) =
        (exact_floats(rets), exact_float(mu), exact_float(omega), exact_float(alpha), exact_float(beta),
         exact_float(h0), exact_float(persistence)) else { return Ok(None) };
    let Ok(dl) = rdates.cast_exact::<PyList>() else { return Ok(None) };
    if dl.len() != r.len() {
        return Ok(None);
    }
    let mut years = Vec::with_capacity(dl.len());
    for d in dl.iter() {
        let Ok(s) = d.cast_exact::<PyString>() else { return Ok(None) };
        years.push(s.to_str()?.to_owned());
    }
    py.detach(|| analyse_core(&r, &years, mu, w, a, b, h0, pers))
}

/// Adds this file's kernels to the extension module.
pub(crate) fn register(m: &Bound<'_, PyModule>) -> PyResult<()> {
    m.add_class::<GarchSeries>()?;
    m.add_function(wrap_pyfunction!(garch_filter_next, m)?)?;
    m.add_function(wrap_pyfunction!(garch_realised, m)?)?;
    m.add_function(wrap_pyfunction!(garch_histogram, m)?)?;
    m.add_function(wrap_pyfunction!(garch_quantile, m)?)?;
    m.add_function(wrap_pyfunction!(garch_half_life, m)?)?;
    m.add_function(wrap_pyfunction!(garch_state_of, m)?)?;
    m.add_function(wrap_pyfunction!(garch_forecast, m)?)?;
    m.add_function(wrap_pyfunction!(garch_vol_state_core, m)?)?;
    m.add_function(wrap_pyfunction!(garch_analyse_core, m)?)?;
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn garch_nll_guards_vanishing_variance() {
        assert_eq!(garch_nll(&[1.0, 2.0], 0.0, 0.0, 0.0, 1.0), f64::INFINITY);
    }

    #[test]
    fn tuple_order_is_lexicographic() {
        assert!(tuple_lt(&[1.0, 2.0, 0.0, 0.0], &[1.0, 3.0, 0.0, 0.0]));
        assert!(!tuple_lt(&[f64::NAN, 1.0, 0.0, 0.0], &[f64::NAN, 0.0, 0.0, 0.0]));
    }
}
