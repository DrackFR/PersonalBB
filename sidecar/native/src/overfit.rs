//! Kernels of `personalbb_worker/overfit.py`: `moments` (the sample statistics behind PSR, MinTRL and DSR) and
//! `pbo_cscv` (probability of backtest overfitting by CSCV), each the bit-identical twin of the Python reference
//! (`overfit._moments_py`, `overfit._pbo_cscv_py`).
//!
//! A kernel returns `None` (the Python reference then answers, with its own result or ValueError) for:
//!   * a sequence that is not an exact list / tuple, an item that is neither an exact float nor an exact int below
//!     2**53 in magnitude, a NaN / ±inf item;
//!   * every input Python rejects (too few observations, zero variance, ragged or constant matrix columns, too few
//!     rows per block, n_blocks / max_combinations / seed outside exact ints of the accepted range);
//!   * an intermediate result Python would raise on or that leaves the finite range (`x ** k` overflow, `math.fsum`
//!     overflow, a non-finite Sharpe).
//! Inside that domain the arithmetic follows the Python expressions in order: `math.fsum` is `py_fsum`, `sum()` is
//! `py_sum`, `x ** k` is `py_fpow` (CPython `float_pow`), the seeded split sample is `PyRandom::sample_range`
//! (`random.Random(seed).sample`), `max(range(n), key=…)` keeps the first of equal items.

use std::collections::BTreeSet;

use pyo3::prelude::*;
use pyo3::types::{PyDict, PyFloat, PyInt, PyList, PyTuple};

use crate::pyfloat::{py_fpow, py_fsum, py_max, py_sum};
use crate::pyrand::PyRandom;

// ------------------------------------------------------------------ arguments

fn seq_items<'py>(obj: &Bound<'py, PyAny>) -> Option<Vec<Bound<'py, PyAny>>> {
    if let Ok(l) = obj.cast_exact::<PyList>() {
        return Some(l.iter().collect());
    }
    if let Ok(t) = obj.cast_exact::<PyTuple>() {
        return Some(t.iter().collect());
    }
    None
}

const TWO53: i64 = 1 << 53;

/// `clean_series` on one item: an exact finite float, or an exact int with |v| < 2**53 (then `float(x)` is exact).
fn num(o: &Bound<'_, PyAny>) -> Option<f64> {
    if let Ok(f) = o.cast_exact::<PyFloat>() {
        let v = f.value();
        return if v.is_finite() { Some(v) } else { None };
    }
    if o.is_exact_instance_of::<PyInt>() {
        let v: i64 = o.extract().ok()?;
        if v > -TWO53 && v < TWO53 {
            return Some(v as f64);
        }
    }
    None
}

fn floats(obj: &Bound<'_, PyAny>) -> Option<Vec<f64>> {
    seq_items(obj)?.iter().map(num).collect()
}

fn exact_int(o: &Bound<'_, PyAny>) -> Option<i64> {
    if o.is_exact_instance_of::<PyInt>() { o.extract().ok() } else { None }
}

// ------------------------------------------------------------------ moments

pub(crate) struct Moments {
    pub n: usize,
    pub mean: f64,
    pub sd: f64,
    pub sr: f64,
    pub skew: f64,
    pub kurt: f64,
}

/// overfit._moments_py on cleaned floats; None where Python raises (n < 3 is handled by the caller).
pub(crate) fn moments_core(r: &[f64]) -> Option<Moments> {
    let n = r.len();
    let nf = n as f64;
    let mu = py_fsum(r.iter().copied())? / nf;
    let d: Vec<f64> = r.iter().map(|x| x - mu).collect();
    let m2 = py_fsum(d.iter().map(|x| x * x))? / nf;
    if m2 <= 0.0 || m2.sqrt() <= 1e-15 * py_max(1.0, mu.abs()) {
        return None; // ValueError: zero variance
    }
    let mut c3 = Vec::with_capacity(n);
    let mut c4 = Vec::with_capacity(n);
    for &x in &d {
        c3.push(py_fpow(x, 3.0)?);
    }
    for &x in &d {
        c4.push(py_fpow(x, 4.0)?);
    }
    let m3 = py_fsum(c3)? / nf;
    let m4 = py_fsum(c4)? / nf;
    let sd = (m2 * nf / (n - 1) as f64).sqrt();
    let p15 = py_fpow(m2, 1.5)?;
    let p2 = py_fpow(m2, 2.0)?;
    if sd == 0.0 || p15 == 0.0 || p2 == 0.0 {
        return None;
    }
    Some(Moments { n, mean: mu, sd, sr: mu / sd, skew: m3 / p15, kurt: m4 / p2 })
}

/// overfit._moments_py(returns): {n, mean, sd, sr, skew, kurtosis}, or None (the Python reference raises or answers).
#[pyfunction]
fn overfit_moments<'py>(py: Python<'py>, returns: &Bound<'py, PyAny>) -> PyResult<Option<Bound<'py, PyDict>>> {
    let Some(r) = floats(returns) else { return Ok(None) };
    if r.len() < 3 {
        return Ok(None);
    }
    let Some(m) = py.detach(|| moments_core(&r)) else { return Ok(None) };
    let o = PyDict::new(py);
    o.set_item("n", m.n)?;
    o.set_item("mean", m.mean)?;
    o.set_item("sd", m.sd)?;
    o.set_item("sr", m.sr)?;
    o.set_item("skew", m.skew)?;
    o.set_item("kurtosis", m.kurt)?;
    Ok(Some(o))
}

// ------------------------------------------------------------------ PBO (CSCV)

/// overfit._sharpe(s1, s2, n): (Sharpe, degenerate).
#[inline]
fn sharpe(s1: f64, s2: f64, n: f64) -> (f64, bool) {
    let mu = s1 / n;
    let var = (s2 - n * mu * mu) / (n - 1.0);
    if var > 1e-30 * py_max(1.0, s2 / n) {
        return (mu / var.sqrt(), false);
    }
    (if mu == 0.0 { 0.0 } else { 1e9f64.copysign(mu) }, true)
}

/// overfit._avg_rank(values, j)
#[inline]
fn avg_rank(values: &[f64], j: usize) -> f64 {
    let x = values[j];
    let below = values.iter().filter(|&&v| v < x).count();
    let equal = values.iter().filter(|&&v| v == x).count();
    below as f64 + (equal + 1) as f64 / 2.0
}

/// math.comb(s, s / 2) for s ≤ 32.
fn comb_half(s: usize) -> u64 {
    let k = s / 2;
    let mut c: u64 = 1;
    for i in 0..k {
        c = c * (s - i) as u64 / (i + 1) as u64;
    }
    c
}

/// itertools.combinations(range(s), k), lexicographic.
fn all_combinations(s: usize, k: usize) -> Vec<Vec<u8>> {
    let mut out = Vec::new();
    let mut idx: Vec<usize> = (0..k).collect();
    loop {
        out.push(idx.iter().map(|&i| i as u8).collect());
        let mut i = k;
        loop {
            if i == 0 {
                return out;
            }
            i -= 1;
            if idx[i] != i + s - k {
                break;
            }
            if i == 0 {
                return out;
            }
        }
        idx[i] += 1;
        for j in i + 1..k {
            idx[j] = idx[j - 1] + 1;
        }
    }
}

pub(crate) struct Pbo {
    pub value: f64,
    pub n_configs: usize,
    pub n_rows: usize,
    pub rows_used: usize,
    pub per: usize,
    pub total: u64,
    pub k: usize,
    pub logit_mean: f64,
    pub logit_median: f64,
    pub slope: Option<f64>,
    pub intercept: Option<f64>,
    pub prob_oos_loss: f64,
    pub is_mean: f64,
    pub oos_mean: f64,
    pub degenerate: u64,
}

/// overfit._pbo_cscv_py after argument checks: rows already cleaned and of equal width ≥ 2; None = decline.
pub(crate) fn pbo_core(rows: &[Vec<f64>], s: usize, max_comb: u64, seed: i128, work: u64, min_rows: usize) -> Option<Pbo> {
    let t = rows.len();
    let n = rows[0].len();
    let per = t / s;
    if per < min_rows {
        return None;
    }
    for j in 0..n {
        let x0 = rows[0][j];
        if rows.iter().all(|r| r[j] == x0) {
            return None; // constant column
        }
    }
    let used = per * s;
    let mut bs1 = vec![vec![0.0f64; n]; s];
    let mut bs2 = vec![vec![0.0f64; n]; s];
    for b in 0..s {
        for j in 0..n {
            bs1[b][j] = py_fsum((b * per..(b + 1) * per).map(|i| rows[i][j]))?;
        }
    }
    for b in 0..s {
        for j in 0..n {
            let mut sq = Vec::with_capacity(per);
            for i in b * per..(b + 1) * per {
                sq.push(py_fpow(rows[i][j], 2.0)?);
            }
            bs2[b][j] = py_fsum(sq)?;
        }
    }
    let half = (per * s / 2) as f64;
    let total = comb_half(s);
    let cap = std::cmp::max(200u64, work / (n as u64 * s as u64));
    let max_comb = std::cmp::min(max_comb, cap);
    let combos: Vec<Vec<u8>> = if total > max_comb {
        let mut rnd = PyRandom::new(seed);
        let mut seen: BTreeSet<Vec<u8>> = BTreeSet::new();
        while (seen.len() as u64) < max_comb {
            let mut c: Vec<u8> = rnd.sample_range(s, s / 2).into_iter().map(|i| i as u8).collect();
            c.sort_unstable();
            seen.insert(c);
        }
        seen.into_iter().collect()
    } else {
        all_combinations(s, s / 2)
    };
    let mut logits = Vec::with_capacity(combos.len());
    let mut is_best = Vec::with_capacity(combos.len());
    let mut oos_best = Vec::with_capacity(combos.len());
    let mut degenerate = 0u64;
    let mut is_sr = vec![0.0f64; n];
    let mut oos_sr = vec![0.0f64; n];
    let mut in_c = vec![false; s];
    let mut oc: Vec<usize> = Vec::with_capacity(s);
    for c in &combos {
        in_c.iter_mut().for_each(|x| *x = false);
        for &b in c {
            in_c[b as usize] = true;
        }
        oc.clear();
        oc.extend((0..s).filter(|&b| !in_c[b]));
        for j in 0..n {
            let (a, da) = sharpe(py_sum(c.iter().map(|&b| bs1[b as usize][j])),
                                 py_sum(c.iter().map(|&b| bs2[b as usize][j])), half);
            let (bb, db) = sharpe(py_sum(oc.iter().map(|&b| bs1[b][j])), py_sum(oc.iter().map(|&b| bs2[b][j])), half);
            if !a.is_finite() || !bb.is_finite() {
                return None;
            }
            degenerate += da as u64 + db as u64;
            is_sr[j] = a;
            oos_sr[j] = bb;
        }
        let mut best = 0usize;
        for j in 1..n {
            if is_sr[j] > is_sr[best] {
                best = j;
            }
        }
        let w = avg_rank(&oos_sr, best) / (n + 1) as f64;
        logits.push((w / (1.0 - w)).ln());
        is_best.push(is_sr[best]);
        oos_best.push(oos_sr[best]);
    }
    let k = logits.len();
    let kf = k as f64;
    let mx = py_fsum(is_best.iter().copied())? / kf;
    let my = py_fsum(oos_best.iter().copied())? / kf;
    let mut dx = Vec::with_capacity(k);
    for &x in &is_best {
        dx.push(py_fpow(x - mx, 2.0)?);
    }
    let sxx = py_fsum(dx)?;
    let slope = if sxx > 0.0 {
        Some(py_fsum(is_best.iter().zip(&oos_best).map(|(x, y)| (x - mx) * (y - my)))? / sxx)
    } else {
        None
    };
    let mut sorted = logits.clone();
    sorted.sort_by(|a, b| a.partial_cmp(b).unwrap()); // stable, like sorted(); logits are finite
    let median = if k % 2 == 1 { sorted[k / 2] } else { (sorted[k / 2 - 1] + sorted[k / 2]) / 2.0 };
    Some(Pbo {
        value: logits.iter().filter(|&&x| x <= 0.0).count() as f64 / kf,
        n_configs: n,
        n_rows: t,
        rows_used: used,
        per,
        total,
        k,
        logit_mean: py_fsum(logits.iter().copied())? / kf,
        logit_median: median,
        slope,
        intercept: slope.map(|sl| my - sl * mx),
        prob_oos_loss: oos_best.iter().filter(|&&y| y < 0.0).count() as f64 / kf,
        is_mean: mx,
        oos_mean: my,
        degenerate,
    })
}

/// overfit._pbo_cscv_py(matrix, n_blocks, max_combinations, seed) with the module constants PBO_WORK and
/// PBO_MIN_ROWS_PER_BLOCK passed in; None = decline (the Python reference answers or raises).
#[pyfunction]
fn overfit_pbo_cscv<'py>(py: Python<'py>, matrix: &Bound<'py, PyAny>, n_blocks: &Bound<'py, PyAny>,
                         max_combinations: &Bound<'py, PyAny>, seed: &Bound<'py, PyAny>, work: u64, min_rows: usize)
                         -> PyResult<Option<Bound<'py, PyDict>>> {
    let Some((s, mc, seed_v)) = pbo_args(n_blocks, max_combinations, seed) else { return Ok(None) };
    let Some(items) = seq_items(matrix) else { return Ok(None) };
    if items.is_empty() {
        return Ok(None);
    }
    let mut rows = Vec::with_capacity(items.len());
    for it in &items {
        let Some(r) = floats(it) else { return Ok(None) };
        if r.is_empty() || (!rows.is_empty() && r.len() != rows_width(&rows)) {
            return Ok(None);
        }
        rows.push(r);
    }
    if rows[0].len() < 2 {
        return Ok(None);
    }
    let Some(p) = py.detach(|| pbo_core(&rows, s, mc, seed_v, work, min_rows)) else { return Ok(None) };
    Ok(Some(pbo_dict(py, &p, n_blocks, seed)?))
}

/// The dict overfit._pbo_cscv_py returns, from a pbo_core result (n_blocks and seed are the caller's objects).
pub(crate) fn pbo_dict<'py>(py: Python<'py>, p: &Pbo, n_blocks: &Bound<'py, PyAny>, seed: &Bound<'py, PyAny>)
                            -> PyResult<Bound<'py, PyDict>> {
    let o = PyDict::new(py);
    o.set_item("value", p.value)?;
    o.set_item("n_configs", p.n_configs)?;
    o.set_item("n_rows", p.n_rows)?;
    o.set_item("rows_used", p.rows_used)?;
    o.set_item("n_blocks", n_blocks)?;
    o.set_item("rows_per_block", p.per)?;
    o.set_item("combinations_total", p.total)?;
    o.set_item("combinations_used", p.k)?;
    let sampled = p.total > p.k as u64;
    o.set_item("sampled", sampled)?;
    if sampled { o.set_item("seed", seed)? } else { o.set_item("seed", py.None())? }
    o.set_item("logit_mean", p.logit_mean)?;
    o.set_item("logit_median", p.logit_median)?;
    o.set_item("degradation_slope", p.slope)?;
    o.set_item("degradation_intercept", p.intercept)?;
    o.set_item("prob_oos_loss", p.prob_oos_loss)?;
    o.set_item("is_sr_mean", p.is_mean)?;
    o.set_item("oos_sr_mean", p.oos_mean)?;
    o.set_item("degenerate_blocks", p.degenerate)?;
    Ok(o)
}

/// The argument checks of overfit_pbo_cscv: (n_blocks, max_combinations, seed) or None (decline).
pub(crate) fn pbo_args(n_blocks: &Bound<'_, PyAny>, max_combinations: &Bound<'_, PyAny>, seed: &Bound<'_, PyAny>)
                       -> Option<(usize, u64, i128)> {
    let s = exact_int(n_blocks)?;
    if !(2..=32).contains(&s) || s % 2 != 0 {
        return None;
    }
    let mc = exact_int(max_combinations)?;
    if mc < 2 {
        return None;
    }
    if !seed.is_exact_instance_of::<PyInt>() {
        return None;
    }
    let seed_v: i128 = seed.extract().ok()?;
    Some((s as usize, mc as u64, seed_v))
}

fn rows_width(rows: &[Vec<f64>]) -> usize {
    rows[0].len()
}

pub(crate) fn register(m: &Bound<'_, PyModule>) -> PyResult<()> {
    m.add_function(wrap_pyfunction!(overfit_moments, m)?)?;
    m.add_function(wrap_pyfunction!(overfit_pbo_cscv, m)?)?;
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn combinations_are_lexicographic_and_complete() {
        let c = all_combinations(6, 3);
        assert_eq!(c.len() as u64, comb_half(6));
        assert_eq!(c[0], vec![0, 1, 2]);
        assert_eq!(c[c.len() - 1], vec![3, 4, 5]);
        assert!(c.windows(2).all(|w| w[0] < w[1]));
        assert_eq!(comb_half(32), 601_080_390);
    }
}
