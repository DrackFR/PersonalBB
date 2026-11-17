//! Kernel of `personalbb_worker/atlas.py`: the joint OLS behind each stock's betas, the bit-identical twin of
//! `nefin.ols` (coefficients, classical and Newey–West standard errors, R²) with `optimiser.inverse` / `solve`,
//! `nefin.newey_west` and `nefin.nw_lags` inside. ATLAS runs one per stock (60 names × 2,520 days: ~90% of the
//! assembly's CPU in Python).
//!
//! `atlas_ols(y, X)` returns the dict `nefin.ols` returns, `False` where `nefin.ols` returns None (too few rows, a
//! singular X'X), or `None` to decline (the caller then runs `nefin.ols`): a sequence that is not an exact list /
//! tuple, an item that is not an exact float (an int would make Python multiply exactly, in int arithmetic),
//! a NaN / ±inf item or X'X entry, ragged rows, `len(X) != len(y)`, no column, or a `(a − ȳ) ** 2` that overflows
//! (OverflowError in Python). Inside that domain every expression follows the Python order: `sum()` is `py_sum`,
//! `max(…, key=abs)` keeps the first of equal items, `max(0.0, v)` is `py_max`.

use std::hint::black_box;

use pyo3::prelude::*;
use pyo3::types::{PyDict, PyFloat, PyList, PyTuple};

use crate::pyfloat::{py_fpow, py_max, py_sum};

fn seq_items<'py>(obj: &Bound<'py, PyAny>) -> Option<Vec<Bound<'py, PyAny>>> {
    if let Ok(l) = obj.cast_exact::<PyList>() {
        return Some(l.iter().collect());
    }
    if let Ok(t) = obj.cast_exact::<PyTuple>() {
        return Some(t.iter().collect());
    }
    None
}

fn exact_floats(obj: &Bound<'_, PyAny>) -> Option<Vec<f64>> {
    seq_items(obj)?
        .iter()
        .map(|o| o.cast_exact::<PyFloat>().ok().map(|f| f.value()).filter(|v| v.is_finite()))
        .collect()
}

/// optimiser.solve(M, rhs, tol=1e-14): Gaussian elimination with partial pivoting; None when singular.
fn solve(m: &[Vec<f64>], rhs: &[f64], tol: f64) -> Option<Vec<f64>> {
    let n = rhs.len();
    let mut a: Vec<Vec<f64>> = m.iter().zip(rhs).map(|(row, &r)| {
        let mut v = row.clone();
        v.push(r);
        v
    }).collect();
    // max((abs(x) for row in M for x in row), default=0.0) or 1.0
    let mut scale: Option<f64> = None;
    for row in m {
        for &x in row {
            let v = x.abs();
            scale = Some(match scale {
                None => v,
                Some(s) => if v > s { v } else { s },
            });
        }
    }
    let scale = match scale.unwrap_or(0.0) {
        s if s == 0.0 => 1.0,
        s => s,
    };
    for col in 0..n {
        let mut piv = col;
        for r in col + 1..n {
            if a[r][col].abs() > a[piv][col].abs() {
                piv = r;
            }
        }
        if a[piv][col].abs() <= tol * scale {
            return None;
        }
        a.swap(col, piv);
        let p = a[col][col];
        for r in col + 1..n {
            let f = a[r][col] / p;
            if f != 0.0 {
                // ar[k] -= f * ac[k] for k in range(col, n + 1)
                let (top, bottom) = a.split_at_mut(r);
                let ac = &top[col];
                let ar = &mut bottom[0];
                for k in col..=n {
                    ar[k] -= f * ac[k];
                }
            }
        }
    }
    let mut x = vec![0.0f64; n];
    for r in (0..n).rev() {
        x[r] = (a[r][n] - py_sum((r + 1..n).map(|k| a[r][k] * x[k]))) / a[r][r];
    }
    Some(x)
}

/// optimiser.inverse(M): column by column through solve; [i][j] = cols[j][i].
fn inverse(m: &[Vec<f64>]) -> Option<Vec<Vec<f64>>> {
    let n = m.len();
    let mut cols = Vec::with_capacity(n);
    for j in 0..n {
        let e: Vec<f64> = (0..n).map(|i| if i == j { 1.0 } else { 0.0 }).collect();
        cols.push(solve(m, &e, 1e-14)?);
    }
    Some((0..n).map(|i| (0..n).map(|j| cols[j][i]).collect()).collect())
}

/// nefin.nw_lags(n) = int(4 * (n / 100) ** (2 / 9))
fn nw_lags(n: usize) -> usize {
    let base = n as f64 / 100.0;
    let p = base.powf(black_box(2.0f64 / 9.0)); // n ≥ 1: base > 0, the C pow (float_pow's general case)
    (4.0 * p) as usize
}

/// nefin.newey_west(X, e, inv, lags): only the diagonal of V is kept by Python, so only it is computed.
fn newey_west(x: &[Vec<f64>], e: &[f64], inv: &[Vec<f64>], lags: usize) -> Vec<f64> {
    let k = x[0].len();
    let u: Vec<Vec<f64>> = (0..k).map(|j| x.iter().zip(e).map(|(row, &ei)| row[j] * ei).collect()).collect();
    let mut s: Vec<Vec<f64>> =
        (0..k).map(|i| (0..k).map(|j| py_sum(u[i].iter().zip(&u[j]).map(|(a, b)| a * b))).collect()).collect();
    let n = e.len();
    for lag in 1..=lags {
        let w = 1.0 - lag as f64 / (lags + 1) as f64;
        let g: Vec<Vec<f64>> = (0..k)
            .map(|i| {
                (0..k)
                    .map(|j| {
                        let m = n.saturating_sub(lag);
                        py_sum((0..m).map(|t| u[i][t + lag] * u[j][t]))
                    })
                    .collect()
            })
            .collect();
        for i in 0..k {
            for j in 0..k {
                s[i][j] += w * (g[i][j] + g[j][i]);
            }
        }
    }
    (0..k)
        .map(|i| {
            let v = py_sum((0..k).flat_map(|a| (0..k).map(move |b| (a, b))).map(|(a, b)| inv[i][a] * s[a][b] * inv[b][i]));
            py_max(0.0, v).sqrt()
        })
        .collect()
}

pub(crate) struct Ols {
    pub beta: Vec<f64>,
    pub se: Vec<f64>,
    pub se_nw: Vec<f64>,
    pub lags: usize,
    pub r2: Option<f64>,
    pub r2_adj: Option<f64>,
    pub n: usize,
    pub s2: f64,
    pub fit: Vec<f64>,
}

pub(crate) enum OlsOut {
    Result(Ols),
    PyNone,
    Decline,
}

/// nefin.ols(y, X) on cleaned inputs (len(X) == len(y), rectangular, k ≥ 1).
pub(crate) fn ols_core(y: &[f64], x: &[Vec<f64>]) -> OlsOut {
    let (n, k) = (y.len(), x[0].len());
    if n <= k + 2 {
        return OlsOut::PyNone;
    }
    let xtx: Vec<Vec<f64>> = (0..k).map(|i| (0..k).map(|j| py_sum(x.iter().map(|r| r[i] * r[j]))).collect()).collect();
    if xtx.iter().flatten().any(|v| !v.is_finite()) {
        return OlsOut::Decline;
    }
    let Some(inv) = inverse(&xtx) else { return OlsOut::PyNone };
    let xty: Vec<f64> = (0..k).map(|i| py_sum(x.iter().zip(y).map(|(r, &yy)| r[i] * yy))).collect();
    let beta: Vec<f64> = (0..k).map(|i| py_sum((0..k).map(|j| inv[i][j] * xty[j]))).collect();
    let fit: Vec<f64> = x.iter().map(|r| py_sum(beta.iter().zip(r).map(|(b, xv)| b * xv))).collect();
    let e: Vec<f64> = y.iter().zip(&fit).map(|(a, b)| a - b).collect();
    let ssr = py_sum(e.iter().map(|v| v * v));
    let my = py_sum(y.iter().copied()) / n as f64;
    let mut sq = Vec::with_capacity(n);
    for &a in y {
        match py_fpow(a - my, 2.0) {
            Some(v) => sq.push(v),
            None => return OlsOut::Decline,
        }
    }
    let sst = py_sum(sq);
    let s2 = ssr / (n - k) as f64;
    let r2 = if sst != 0.0 { Some(1.0 - ssr / sst) } else { None };
    let se = (0..k).map(|i| py_max(0.0, s2 * inv[i][i]).sqrt()).collect();
    let lags = nw_lags(n);
    let se_nw = newey_west(x, &e, &inv, lags);
    let r2_adj = r2.map(|r| 1.0 - (1.0 - r) * (n - 1) as f64 / (n - k) as f64);
    OlsOut::Result(Ols { beta, se, se_nw, lags, r2, r2_adj, n, s2, fit })
}

/// nefin.ols(y, X): the same dict, False where nefin.ols returns None, None to decline (see the module doc).
#[pyfunction]
#[pyo3(name = "atlas_ols")]
fn atlas_ols_py<'py>(py: Python<'py>, y: &Bound<'py, PyAny>, x: &Bound<'py, PyAny>) -> PyResult<Option<Bound<'py, PyAny>>> {
    let Some(yv) = exact_floats(y) else { return Ok(None) };
    let Some(rows) = seq_items(x) else { return Ok(None) };
    if rows.len() != yv.len() || rows.is_empty() {
        return Ok(None);
    }
    let mut xv = Vec::with_capacity(rows.len());
    for r in &rows {
        let Some(v) = exact_floats(r) else { return Ok(None) };
        if v.is_empty() || (!xv.is_empty() && v.len() != xv_width(&xv)) {
            return Ok(None);
        }
        xv.push(v);
    }
    let r = py.detach(|| ols_core(&yv, &xv));
    let o = match r {
        OlsOut::Decline => return Ok(None),
        OlsOut::PyNone => return Ok(Some(pyo3::types::PyBool::new(py, false).to_owned().into_any())),
        OlsOut::Result(o) => o,
    };
    let d = PyDict::new(py);
    d.set_item("beta", o.beta)?;
    d.set_item("se", o.se)?;
    d.set_item("se_nw", o.se_nw)?;
    d.set_item("lags", o.lags)?;
    d.set_item("r2", o.r2)?;
    d.set_item("r2_adj", o.r2_adj)?;
    d.set_item("n", o.n)?;
    d.set_item("s2", o.s2)?;
    d.set_item("fit", o.fit)?;
    Ok(Some(d.into_any()))
}

fn xv_width(xv: &[Vec<f64>]) -> usize {
    xv[0].len()
}

pub(crate) fn register(m: &Bound<'_, PyModule>) -> PyResult<()> {
    m.add_function(wrap_pyfunction!(atlas_ols_py, m)?)?;
    Ok(())
}
