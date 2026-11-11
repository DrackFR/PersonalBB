//! Kernels of `personalbb_worker/risk.py`.
//!
//! Protocol: every function returns `None` when it declines its input, and the Python wrapper then runs the
//! reference implementation, which gives the result or raises the exact exception. A kernel declines:
//!   * values that are not exact Python floats where the Python code would do arithmetic on them (an `int` or a
//!     `bool` changes Python's results or output types), lists that are not exact lists, keys that are not `str`;
//!   * a NaN that would go through `sorted` (CPython's merge order with NaN is not a total order: not twinned);
//!   * every input on which the Python code raises (ZeroDivisionError, IndexError, OverflowError of `x ** 2`, …).
//!
//! Everything else is bit-identical (Python evaluation order and parenthesisation, `py_sum` for `sum()`).

use pyo3::prelude::*;
use pyo3::types::{PyDict, PyFloat, PyList, PyString};

use crate::pyfloat::{py_max, py_pow2, py_sum};

// ------------------------------------------------------------------ conversions (decline = None)

/// An exact Python float.
fn fl(o: &Bound<'_, PyAny>) -> Option<f64> {
    o.cast_exact::<PyFloat>().ok().map(|x| x.value())
}

/// An exact list of exact floats.
fn floats(o: &Bound<'_, PyAny>) -> Option<Vec<f64>> {
    let l = o.cast_exact::<PyList>().ok()?;
    let mut v = Vec::with_capacity(l.len());
    for x in l.iter() {
        v.push(fl(&x)?);
    }
    Some(v)
}

/// An exact list of exact lists of exact floats.
fn float_rows(o: &Bound<'_, PyAny>) -> Option<Vec<Vec<f64>>> {
    let l = o.cast_exact::<PyList>().ok()?;
    let mut v = Vec::with_capacity(l.len());
    for x in l.iter() {
        v.push(floats(&x)?);
    }
    Some(v)
}

/// An exact list of `str`.
fn strs(o: &Bound<'_, PyAny>) -> Option<Vec<String>> {
    let l = o.cast_exact::<PyList>().ok()?;
    let mut v = Vec::with_capacity(l.len());
    for x in l.iter() {
        v.push(x.cast_exact::<PyString>().ok()?.to_str().ok()?.to_owned());
    }
    Some(v)
}

/// Python `x ** 2` on a float, declining where CPython raises OverflowError (a finite x whose square overflows).
#[inline]
fn pow2(x: f64) -> Option<f64> {
    let r = py_pow2(x);
    if r.is_infinite() && x.is_finite() {
        return None;
    }
    Some(r)
}

/// `bisect.bisect_right(a, x)` (CPython's loop, also for an unsorted list).
fn bisect_right(a: &[String], x: &str) -> usize {
    let (mut lo, mut hi) = (0usize, a.len());
    while lo < hi {
        let mid = (lo + hi) / 2;
        if x < a[mid].as_str() {
            hi = mid;
        } else {
            lo = mid + 1;
        }
    }
    lo
}

// ------------------------------------------------------------------ pure statistics

/// Twin of `risk.tail_k(n, conf)`: max(1, ceil(n (1 − conf) − 1e-9)); None where `math.ceil` raises.
fn tail_k(n: usize, conf: f64) -> Option<usize> {
    let x = (n as f64) * (1.0 - conf) - 1e-9;
    if !x.is_finite() {
        return None;
    }
    let c = x.ceil();
    if c > 9007199254740992.0 {
        return None; // beyond 2^53 the int Python builds and float(k) are not this f64: not twinned
    }
    Some(if c > 1.0 { c as usize } else { 1 })
}

/// `sorted(xs)` for floats without NaN (stable: −0.0 and 0.0 keep their order, as in CPython).
fn sorted_no_nan(xs: &[f64]) -> Option<Vec<f64>> {
    if xs.iter().any(|x| x.is_nan()) {
        return None;
    }
    let mut s = xs.to_vec();
    s.sort_by(|a, b| a.partial_cmp(b).unwrap());
    Some(s)
}

/// Twin of `risk.hist_var_es(rets, conf)`.
fn hist_var_es(rets: &[f64], conf: f64) -> Option<(f64, f64)> {
    let s = sorted_no_nan(rets)?;
    let k = tail_k(s.len(), conf)?;
    if k > s.len() {
        return None; // IndexError on s[k - 1]
    }
    Some((-s[k - 1], -py_sum(s[..k].iter().copied()) / k as f64))
}

/// Twin of `risk._cov_matrix(cols)` (the matrix is symmetric bit for bit: a·b == b·a).
fn cov_matrix(cols: &[Vec<f64>]) -> Option<Vec<Vec<f64>>> {
    let k = cols.len();
    let n = cols.first()?.len();
    if n < 2 {
        return None; // n == 0: ZeroDivisionError in the means; n == 1: in / (n − 1)
    }
    let nf = n as f64;
    let dev: Vec<Vec<f64>> = cols
        .iter()
        .map(|c| {
            let mu = py_sum(c.iter().copied()) / nf;
            c.iter().map(|&a| a - mu).collect()
        })
        .collect();
    let d = (n - 1) as f64;
    let mut out = vec![vec![0.0f64; k]; k];
    for i in 0..k {
        for j in i..k {
            let v = py_sum(dev[i].iter().zip(&dev[j]).map(|(a, b)| a * b)) / d;
            out[i][j] = v;
            out[j][i] = v;
        }
    }
    Some(out)
}

type Euler = (f64, Vec<f64>, Vec<f64>);

/// Twin of `risk._euler(weights, cov)`.
fn euler(w: &[f64], cov: &[Vec<f64>]) -> Option<Euler> {
    let k = w.len();
    let mut sw = Vec::with_capacity(k);
    for i in 0..k {
        let row = cov.get(i)?;
        if row.len() < k {
            return None; // IndexError
        }
        sw.push(py_sum((0..k).map(|j| row[j] * w[j])));
    }
    let sigma = py_max(0.0, py_sum(w.iter().zip(&sw).map(|(a, b)| a * b))).sqrt();
    let marginal: Vec<f64> = sw.iter().map(|&s| if sigma != 0.0 { s / sigma } else { 0.0 }).collect();
    let component = w.iter().zip(&marginal).map(|(a, b)| a * b).collect();
    Some((sigma, marginal, component))
}

/// Twin of `risk.tail_contrib(weights, cols, port, conf)`.
fn tail_contrib(w: &[f64], cols: &[Vec<f64>], port: &[f64], conf: f64) -> Option<Vec<f64>> {
    let k = tail_k(port.len(), conf)?;
    if port.iter().any(|x| x.is_nan()) {
        return None;
    }
    let mut tail: Vec<usize> = (0..port.len()).collect();
    tail.sort_by(|&a, &b| port[a].partial_cmp(&port[b]).unwrap());
    tail.truncate(k);
    let mut out = Vec::with_capacity(w.len());
    for (&wi, c) in w.iter().zip(cols) {
        let mut acc = Vec::with_capacity(tail.len());
        for &t in &tail {
            acc.push(*c.get(t)?);
        }
        out.push(-wi * py_sum(acc) / k as f64);
    }
    Some(out)
}

/// Twin of `risk._corr_py(cols)`.
fn corr(cols: &[Vec<f64>]) -> Option<Vec<Vec<f64>>> {
    let cov = cov_matrix(cols)?;
    let k = cols.len();
    let sd: Vec<f64> = (0..k).map(|i| cov[i][i].sqrt()).collect(); // diagonal ≥ 0 or NaN: no domain error
    let mut out = vec![vec![0.0f64; k]; k];
    for i in 0..k {
        for j in 0..k {
            out[i][j] = if sd[i] != 0.0 && sd[j] != 0.0 {
                let den = sd[i] * sd[j];
                if den == 0.0 {
                    return None; // underflow: ZeroDivisionError
                }
                cov[i][j] / den
            } else if i == j {
                1.0
            } else {
                0.0
            };
        }
    }
    Some(out)
}

/// Twin of the window σ of `risk._garch_core_py` (`window_sd`): √(Σ(x − Σc/n)² / (n − 1)) (Python recomputes Σc/n per x: the same value).
fn sample_sd(c: &[f64], n: usize) -> Option<f64> {
    if n < 2 {
        return None; // ZeroDivisionError
    }
    let mu = py_sum(c.iter().copied()) / n as f64;
    let mut sq = Vec::with_capacity(c.len());
    for &x in c {
        sq.push(pow2(x - mu)?);
    }
    Some((py_sum(sq) / (n - 1) as f64).sqrt())
}

// ------------------------------------------------------------------ exported twins of the small functions

/// risk.tail_k(n, conf)
#[pyfunction]
fn risk_tail_k(n: usize, conf: &Bound<'_, PyAny>) -> Option<usize> {
    tail_k(n, fl(conf)?)
}

/// risk.hist_var_es(rets, conf) -> (VaR, ES), or None (declined).
#[pyfunction]
fn risk_hist_var_es(py: Python<'_>, rets: &Bound<'_, PyAny>, conf: &Bound<'_, PyAny>) -> Option<(f64, f64)> {
    let (rets, conf) = (floats(rets)?, fl(conf)?);
    py.detach(|| hist_var_es(&rets, conf))
}

/// risk.cov_matrix(cols), or None (declined).
#[pyfunction]
fn risk_cov_matrix(py: Python<'_>, cols: &Bound<'_, PyAny>) -> Option<Vec<Vec<f64>>> {
    let cols = float_rows(cols)?;
    py.detach(|| cov_matrix(&cols))
}

/// risk.euler(weights, cov) -> (σ, marginal, component), or None (declined).
#[pyfunction]
fn risk_euler(weights: &Bound<'_, PyAny>, cov: &Bound<'_, PyAny>) -> Option<Euler> {
    euler(&floats(weights)?, &float_rows(cov)?)
}

/// risk.tail_contrib(weights, cols, port, conf), or None (declined).
#[pyfunction]
fn risk_tail_contrib(py: Python<'_>, weights: &Bound<'_, PyAny>, cols: &Bound<'_, PyAny>, port: &Bound<'_, PyAny>,
                     conf: &Bound<'_, PyAny>) -> Option<Vec<f64>> {
    let (w, cols, port, conf) = (floats(weights)?, float_rows(cols)?, floats(port)?, fl(conf)?);
    py.detach(|| tail_contrib(&w, &cols, &port, conf))
}

/// risk._corr(cols), or None (declined).
#[pyfunction]
fn risk_corr(py: Python<'_>, cols: &Bound<'_, PyAny>) -> Option<Vec<Vec<f64>>> {
    let cols = float_rows(cols)?;
    py.detach(|| corr(&cols))
}

/// risk.span_sigma(own, by, a, b) -> (σ, sessions), or None (declined).
#[pyfunction]
fn risk_span_sigma(own: &Bound<'_, PyAny>, by: &Bound<'_, PyAny>, a: &str, b: &str) -> Option<(f64, usize)> {
    let own = strs(own)?;
    let by = by.cast_exact::<PyDict>().ok()?;
    let (lo, hi) = (bisect_right(&own, a), bisect_right(&own, b));
    let mut sq = Vec::new();
    for x in own.get(lo..hi.max(lo)).unwrap_or(&[]) {
        sq.push(pow2(fl(&by.get_item(x.as_str()).ok()??)?)?);
    }
    Some((py_sum(sq).sqrt(), hi.saturating_sub(lo)))
}

/// risk._n_since(c, since): number of keys ≥ since, or None (declined: a key that is not a str).
#[pyfunction]
fn risk_n_since(c: &Bound<'_, PyAny>, since: &str) -> Option<usize> {
    let c = c.cast_exact::<PyDict>().ok()?;
    let mut n = 0usize;
    for (k, _) in c.iter() {
        if k.cast_exact::<PyString>().ok()?.to_str().ok()? >= since {
            n += 1;
        }
    }
    Some(n)
}

/// risk._sample_z(c, n) -> (sd, z), or None (declined); twin of `risk._sample_z_py`.
#[pyfunction]
fn risk_sample_z(c: &Bound<'_, PyAny>, n: usize) -> Option<(f64, Vec<f64>)> {
    let c = floats(c)?;
    if n == 0 {
        return None; // ZeroDivisionError
    }
    let mu = py_sum(c.iter().copied()) / n as f64;
    let sd = if n > 1 {
        let mut sq = Vec::with_capacity(c.len());
        for &x in &c {
            sq.push(pow2(x - mu)?);
        }
        (py_sum(sq) / (n - 1) as f64).sqrt()
    } else {
        0.0
    };
    let z = c.iter().map(|&x| if sd != 0.0 { (x - mu) / sd } else { 0.0 }).collect();
    Some((sd, z))
}

// ------------------------------------------------------------------ dates

/// One series' entries kept by `common_dates` (truthy close, date ≥ since), sorted by date.
type Kept<'a> = Vec<(&'a str, f64)>;

/// Collects the string keys and float/None values of a dict of dicts, so the &str can borrow from them.
fn collect_series<'py>(series: &Bound<'py, PyAny>) -> Option<Vec<(Bound<'py, PyAny>, Vec<(Bound<'py, PyString>, Option<f64>)>)>> {
    let series = series.cast_exact::<PyDict>().ok()?;
    let mut out = Vec::with_capacity(series.len());
    for (k, s) in series.iter() {
        let s = s.cast_exact::<PyDict>().ok()?;
        let mut v = Vec::with_capacity(s.len());
        for (d, c) in s.iter() {
            let c = if c.is_none() { None } else { Some(fl(&c)?) };
            v.push((d.cast_exact::<PyString>().ok()?.clone(), c));
        }
        out.push((k, v));
    }
    Some(out)
}

/// `{d for d, c in s.items() if c and d >= since}` for each series, each sorted by date.
fn kept<'a>(raw: &'a [(Bound<'_, PyAny>, Vec<(Bound<'_, PyString>, Option<f64>)>)], since: &str) -> Option<Vec<Kept<'a>>> {
    let mut out = Vec::with_capacity(raw.len());
    for (_, s) in raw {
        let mut v: Kept<'a> = Vec::with_capacity(s.len());
        for (d, c) in s {
            if let Some(c) = *c {
                if c != 0.0 {
                    let d = d.to_str().ok()?;
                    if d >= since {
                        v.push((d, c));
                    }
                }
            }
        }
        if v.windows(2).any(|p| p[0].0 >= p[1].0) {
            v.sort_by(|a, b| a.0.cmp(b.0)); // keys are distinct
        }
        out.push(v);
    }
    Some(out)
}

/// `sorted(set.intersection(*sets))` of the kept dates (sorted merge).
fn intersect<'a>(kept: &[Kept<'a>]) -> Vec<&'a str> {
    let Some(first) = kept.first() else { return Vec::new() };
    let mut common: Vec<&'a str> = first.iter().map(|e| e.0).collect();
    for s in &kept[1..] {
        let (mut i, mut out) = (0usize, Vec::with_capacity(common.len()));
        for &d in &common {
            while i < s.len() && s[i].0 < d {
                i += 1;
            }
            if i < s.len() && s[i].0 == d {
                out.push(d);
            }
        }
        common = out;
    }
    common
}

/// risk.common_dates(series, since), or None (declined).
#[pyfunction]
fn risk_common_dates(series: &Bound<'_, PyAny>, since: &str) -> Option<Vec<String>> {
    let raw = collect_series(series)?;
    let kept = kept(&raw, since)?;
    Some(intersect(&kept).into_iter().map(str::to_owned).collect())
}

/// risk.align(series, since) -> (dates, {key: returns}), or None (declined).
#[pyfunction]
fn risk_align<'py>(py: Python<'py>, series: &Bound<'py, PyAny>, since: &str) -> PyResult<Option<(Vec<String>, Bound<'py, PyDict>)>> {
    let Some(raw) = collect_series(series) else { return Ok(None) };
    let Some(kept) = kept(&raw, since) else { return Ok(None) };
    let common = intersect(&kept);
    let out = PyDict::new(py);
    for ((key, _), s) in raw.iter().zip(&kept) {
        // values on the common dates (both sorted): s[b] / s[a] − 1 for consecutive common dates
        let mut vals = Vec::with_capacity(common.len());
        let mut i = 0usize;
        for &d in &common {
            while s[i].0 != d {
                i += 1;
            }
            vals.push(s[i].1);
        }
        let rets: Vec<f64> = vals.windows(2).map(|p| p[1] / p[0] - 1.0).collect();
        out.set_item(key, rets)?;
    }
    let dates = common.iter().skip(1).map(|d| (*d).to_owned()).collect();
    Ok(Some((dates, out)))
}

// ------------------------------------------------------------------ analyse / garch_var numeric cores

type Core = (Vec<f64>, Vec<Vec<f64>>, f64, Vec<f64>, Vec<f64>, Vec<(f64, f64)>, Vec<f64>, Vec<f64>);

/// Twin of `risk._analyse_core_py(cols, w, n, confs, conf)`.
fn analyse_core(cols: &[Vec<f64>], w: &[f64], n: usize, confs: &[f64], conf: f64) -> Option<Core> {
    let mut port = Vec::with_capacity(n);
    for t in 0..n {
        let mut acc = Vec::with_capacity(w.len());
        for (&wi, c) in w.iter().zip(cols) {
            acc.push(wi * *c.get(t)?);
        }
        port.push(py_sum(acc));
    }
    let cov = cov_matrix(cols)?;
    let (sigma, marginal, component) = euler(w, &cov)?;
    let mut hist = Vec::with_capacity(confs.len());
    for &c in confs {
        hist.push(hist_var_es(&port, c)?);
    }
    let mut idx = Vec::with_capacity(n + 1);
    idx.push(1.0f64);
    for &r in &port {
        let last = idx[idx.len() - 1];
        idx.push(last * (1.0 + r));
    }
    let tails = tail_contrib(w, cols, &port, conf)?;
    Some((port, cov, sigma, marginal, component, hist, idx, tails))
}

/// risk._analyse_core(cols, w, n, confs, conf)
///   -> (port, cov, σ, marginal, component, [(VaR, ES) per conf], index, tail contributions), or None (declined).
#[pyfunction]
fn risk_analyse_core(py: Python<'_>, cols: &Bound<'_, PyAny>, w: &Bound<'_, PyAny>, n: usize,
                     confs: &Bound<'_, PyAny>, conf: &Bound<'_, PyAny>) -> Option<Core> {
    let (cols, w, confs, conf) = (float_rows(cols)?, floats(w)?, floats(confs)?, fl(conf)?);
    py.detach(|| analyse_core(&cols, &w, n, &confs, conf))
}

type GarchCore = (Vec<Vec<f64>>, f64, Vec<f64>, Vec<(f64, f64)>, Vec<f64>);

/// Twin of `risk._garch_core_py(w, s_next, zc, cols, n, confs)`.
fn garch_core(w: &[f64], s_next: &[f64], zc: &[Vec<f64>], cols: &[Vec<f64>], n: usize, confs: &[f64]) -> Option<GarchCore> {
    let mut scen = Vec::with_capacity(n);
    for t in 0..n {
        let mut acc = Vec::with_capacity(w.len());
        for ((&wi, &si), zi) in w.iter().zip(s_next).zip(zc) {
            acc.push(wi * si * *zi.get(t)?);
        }
        scen.push(py_sum(acc));
    }
    let r = corr(zc)?;
    let k = s_next.len();
    let mut cov = vec![vec![0.0f64; k]; k];
    for i in 0..k {
        for j in 0..k {
            cov[i][j] = s_next[i] * s_next[j] * *r.get(i)?.get(j)?;
        }
    }
    let (sigma_p, _, comp) = euler(w, &cov)?;
    let mut hist = Vec::with_capacity(confs.len());
    for &c in confs {
        hist.push(hist_var_es(&scen, c)?);
    }
    let mut window_sd = Vec::with_capacity(cols.len());
    for c in cols {
        window_sd.push(sample_sd(c, n)?);
    }
    Some((r, sigma_p, comp, hist, window_sd))
}

/// risk._garch_core(w, s_next, zc, cols, n, confs) -> (R, σ_p, components, [(VaR, ES) per conf], window σ), or None.
#[pyfunction]
fn risk_garch_core(py: Python<'_>, w: &Bound<'_, PyAny>, s_next: &Bound<'_, PyAny>, zc: &Bound<'_, PyAny>,
                   cols: &Bound<'_, PyAny>, n: usize, confs: &Bound<'_, PyAny>) -> Option<GarchCore> {
    let (w, s_next, zc, cols, confs) = (floats(w)?, floats(s_next)?, float_rows(zc)?, float_rows(cols)?, floats(confs)?);
    py.detach(|| garch_core(&w, &s_next, &zc, &cols, n, &confs))
}

/// The common dates of `garch_var` held on the Rust side: `z()` is the standardised-residual loop of one holding
/// (twin of `risk._garch_z`), so the 2 × n date strings are converted once for all holdings.
#[pyclass(frozen, module = "personalbb_worker._pbbnative")]
struct RiskSpans {
    /// (prev_dates, dates); None when they are not lists of str (every z() then declines).
    dates: Option<(Vec<String>, Vec<String>)>,
}

#[pymethods]
impl RiskSpans {
    #[new]
    fn new(prev_dates: &Bound<'_, PyAny>, dates: &Bound<'_, PyAny>) -> Self {
        RiskSpans { dates: strs(prev_dates).zip(strs(dates)) }
    }

    /// risk._garch_z(own, by, prev_dates, dates, c, g, last) on the stored dates, or None (declined). Python reads
    /// g["mu"] only when a residual needs it: it is fetched up front here (a dict read has no side effect) and a missing
    /// or non-float value declines only if a residual needs it (Python then raises the KeyError itself).
    fn z(&self, py: Python<'_>, own: &Bound<'_, PyAny>, by: &Bound<'_, PyAny>, c: &Bound<'_, PyAny>,
         g: &Bound<'_, PyAny>, last: &Bound<'_, PyAny>) -> Option<Vec<f64>> {
        let (prev, dates) = self.dates.as_ref()?;
        let own = strs(own)?;
        let by = by.cast_exact::<PyDict>().ok()?;
        let mut sig = Vec::with_capacity(own.len());
        for x in &own {
            sig.push(fl(&by.get_item(x.as_str()).ok()??)?);
        }
        let c = floats(c)?;
        let g = g.cast_exact::<PyDict>().ok()?;
        let mu: Option<f64> = g.get_item("mu").ok().flatten().and_then(|v| fl(&v));
        let last = fl(last)?;
        py.detach(|| garch_z(&own, &sig, prev, dates, &c, mu, last))
    }
}

/// Twin of `risk._garch_z` on extracted inputs (`sig[k]` = by[own[k]]; `mu` None = missing or not a float).
fn garch_z(own: &[String], sig: &[f64], prev: &[String], dates: &[String], c: &[f64], mu: Option<f64>, last: f64)
           -> Option<Vec<f64>> {
    let n = prev.len().min(dates.len()).min(c.len());
    let mut z = Vec::with_capacity(n);
    let mut sq = Vec::new();
    for t in 0..n {
        let (lo, hi) = (bisect_right(own, &prev[t]), bisect_right(own, &dates[t]));
        sq.clear();
        if hi > lo {
            for &v in &sig[lo..hi] {
                sq.push(pow2(v)?);
            }
        }
        let (mut s, mut m) = (py_sum(sq.iter().copied()).sqrt(), hi.saturating_sub(lo));
        if s == 0.0 {
            (s, m) = (last, 1);
        }
        z.push(if s != 0.0 { (c[t] - m as f64 * mu?) / s } else { 0.0 });
    }
    Some(z)
}

/// Adds this file's kernels to the extension module.
pub(crate) fn register(m: &Bound<'_, PyModule>) -> PyResult<()> {
    m.add_function(wrap_pyfunction!(risk_tail_k, m)?)?;
    m.add_function(wrap_pyfunction!(risk_hist_var_es, m)?)?;
    m.add_function(wrap_pyfunction!(risk_cov_matrix, m)?)?;
    m.add_function(wrap_pyfunction!(risk_euler, m)?)?;
    m.add_function(wrap_pyfunction!(risk_tail_contrib, m)?)?;
    m.add_function(wrap_pyfunction!(risk_corr, m)?)?;
    m.add_function(wrap_pyfunction!(risk_span_sigma, m)?)?;
    m.add_function(wrap_pyfunction!(risk_n_since, m)?)?;
    m.add_function(wrap_pyfunction!(risk_sample_z, m)?)?;
    m.add_function(wrap_pyfunction!(risk_common_dates, m)?)?;
    m.add_function(wrap_pyfunction!(risk_align, m)?)?;
    m.add_function(wrap_pyfunction!(risk_analyse_core, m)?)?;
    m.add_function(wrap_pyfunction!(risk_garch_core, m)?)?;
    m.add_class::<RiskSpans>()?;
    Ok(())
}
