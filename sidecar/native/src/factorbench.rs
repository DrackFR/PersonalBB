//! Kernel of `personalbb_worker/factorbench.py`: `factorbench_stats(sig, rets, q, min_names)`, the bit-identical twin
//! of `factorbench.factor_stats` (with `ranks`, `pearson`, `spearman` and `buckets` inside).
//!
//! It returns `None` (the caller `factorbench._kernel` then runs the Python reference) for: a sequence that is not an
//! exact list / tuple; an item that is neither None nor an exact finite float (an int, a bool, a NaN, ±inf); sig rows
//! of different lengths; `rets` empty, a horizon without exactly M months, or a month whose length differs from the
//! signal row; `q` or `min_names` not an exact int (q in 1…10,000); a Pearson denominator that underflows to 0
//! (ZeroDivisionError in Python). Inside that domain: `math.fsum` is `py_fsum`, `x ** 2` is `py_fpow`, Python's
//! stable `sorted` is a stable sort (ties keep their order, -0.0 equals 0.0), the bucket sums add left to right.

use pyo3::prelude::*;
use pyo3::types::{PyDict, PyFloat, PyInt, PyList, PyTuple};

use crate::pyfloat::{py_fpow, py_fsum};

fn seq_items<'py>(obj: &Bound<'py, PyAny>) -> Option<Vec<Bound<'py, PyAny>>> {
    if let Ok(l) = obj.cast_exact::<PyList>() {
        return Some(l.iter().collect());
    }
    if let Ok(t) = obj.cast_exact::<PyTuple>() {
        return Some(t.iter().collect());
    }
    None
}

/// Items that are None or exact finite floats.
fn opt_floats(obj: &Bound<'_, PyAny>) -> Option<Vec<Option<f64>>> {
    seq_items(obj)?
        .iter()
        .map(|o| {
            if o.is_none() {
                return Some(None);
            }
            let v = o.cast_exact::<PyFloat>().ok()?.value();
            if v.is_finite() { Some(Some(v)) } else { None }
        })
        .collect()
}

fn exact_int(o: &Bound<'_, PyAny>) -> Option<i64> {
    if o.is_exact_instance_of::<PyInt>() { o.extract().ok() } else { None }
}

/// factorbench.ranks
fn ranks(xs: &[f64]) -> Vec<f64> {
    let mut order: Vec<usize> = (0..xs.len()).collect();
    order.sort_by(|&a, &b| xs[a].partial_cmp(&xs[b]).unwrap()); // stable; finite values
    let mut out = vec![0.0f64; xs.len()];
    let mut i = 0usize;
    while i < order.len() {
        let mut j = i;
        while j + 1 < order.len() && xs[order[j + 1]] == xs[order[i]] {
            j += 1;
        }
        let r = (i + j) as f64 / 2.0 + 1.0;
        for k in i..=j {
            out[order[k]] = r;
        }
        i = j + 1;
    }
    out
}

/// factorbench.pearson: Ok(Some/None) as Python, Err(()) = decline.
fn pearson(a: &[f64], b: &[f64]) -> Result<Option<f64>, ()> {
    let n = a.len();
    if n < 3 {
        return Ok(None);
    }
    let nf = n as f64;
    let ma = py_fsum(a.iter().copied()).ok_or(())? / nf;
    let mb = py_fsum(b.iter().copied()).ok_or(())? / nf;
    let sab = py_fsum(a.iter().zip(b).map(|(x, y)| (x - ma) * (y - mb))).ok_or(())?;
    let mut sq = Vec::with_capacity(n);
    for &x in a {
        sq.push(py_fpow(x - ma, 2.0).ok_or(())?);
    }
    let saa = py_fsum(sq.drain(..)).ok_or(())?;
    for &y in b {
        sq.push(py_fpow(y - mb, 2.0).ok_or(())?);
    }
    let sbb = py_fsum(sq).ok_or(())?;
    if saa <= 0.0 || sbb <= 0.0 {
        return Ok(None);
    }
    let d = (saa * sbb).sqrt();
    if d == 0.0 {
        return Err(());
    }
    Ok(Some(sab / d))
}

fn spearman(a: &[f64], b: &[f64]) -> Result<Option<f64>, ()> {
    pearson(&ranks(a), &ranks(b))
}

/// factorbench.buckets
fn buckets(sig: &[Option<f64>], q: usize) -> Vec<Option<usize>> {
    let mut idx: Vec<usize> = (0..sig.len()).filter(|&i| sig[i].is_some()).collect();
    idx.sort_by(|&a, &b| sig[a].unwrap().partial_cmp(&sig[b].unwrap()).unwrap().then(a.cmp(&b)));
    let mut out = vec![None; sig.len()];
    let n = idx.len();
    for (r, &i) in idx.iter().enumerate() {
        out[i] = Some(r * q / n);
    }
    out
}

pub(crate) struct Stats {
    pub ic: Vec<Vec<Option<f64>>>,
    pub n: Vec<usize>,
    pub qret: Vec<Option<Vec<f64>>>,
    pub turn_top: Vec<Option<f64>>,
    pub turn_bot: Vec<Option<f64>>,
    pub rank_ac: Vec<Option<f64>>,
}

/// factorbench.factor_stats on validated shapes: sig M × N, rets H × M × N (H ≥ 1). Err(()) = decline.
pub(crate) fn stats_core(sig: &[Vec<Option<f64>>], rets: &[Vec<Vec<Option<f64>>>], q: usize, min_names: i64)
                         -> Result<Stats, ()> {
    let m_n = sig.len();
    let h_n = rets.len();
    let mut st = Stats { ic: vec![vec![None; m_n]; h_n], n: vec![0; m_n], qret: vec![None; m_n],
                         turn_top: vec![None; m_n], turn_bot: vec![None; m_n], rank_ac: vec![None; m_n] };
    let mut prev_top: Option<Vec<bool>> = None;
    let mut prev_bot: Option<Vec<bool>> = None;
    let mut prev_sig: Option<Vec<Option<f64>>> = None;
    for m in 0..m_n {
        let row = &sig[m];
        let r1 = &rets[0][m];
        let use_: Vec<usize> = (0..row.len()).filter(|&i| row[i].is_some() && r1[i].is_some()).collect();
        st.n[m] = use_.len();
        if (use_.len() as i64) < min_names {
            prev_top = None;
            prev_bot = None;
            prev_sig = None;
            continue;
        }
        let mut s_now: Vec<Option<f64>> = vec![None; row.len()];
        for &i in &use_ {
            s_now[i] = row[i];
        }
        for h in 0..h_n {
            let rh = &rets[h][m];
            let pair: Vec<usize> = use_.iter().copied().filter(|&i| rh[i].is_some()).collect();
            if pair.len() as i64 >= min_names {
                let a: Vec<f64> = pair.iter().map(|&i| row[i].unwrap()).collect();
                let b: Vec<f64> = pair.iter().map(|&i| rh[i].unwrap()).collect();
                st.ic[h][m] = spearman(&a, &b)?;
            }
        }
        let b = buckets(&s_now, q);
        let mut sums = vec![0.0f64; q];
        let mut cnt = vec![0usize; q];
        for &i in &use_ {
            let k = b[i].unwrap();
            sums[k] += r1[i].unwrap();
            cnt[k] += 1;
        }
        st.qret[m] = Some((0..q).map(|k| if cnt[k] != 0 { sums[k] / cnt[k] as f64 } else { 0.0 }).collect());
        let mut top = vec![false; row.len()];
        let mut bot = vec![false; row.len()];
        let (mut n_top, mut n_bot) = (0usize, 0usize);
        for &i in &use_ {
            if b[i] == Some(q - 1) {
                top[i] = true;
                n_top += 1;
            }
            if b[i] == Some(0) {
                bot[i] = true;
                n_bot += 1;
            }
        }
        if let (Some(pt), Some(pb)) = (&prev_top, &prev_bot) {
            let inter = |cur: &[bool], prev: &[bool]| cur.iter().zip(prev).filter(|(a, b)| **a && **b).count();
            st.turn_top[m] = if n_top > 0 { Some(1.0 - inter(&top, pt) as f64 / n_top as f64) } else { None };
            st.turn_bot[m] = if n_bot > 0 { Some(1.0 - inter(&bot, pb) as f64 / n_bot as f64) } else { None };
        }
        if let Some(ps) = &prev_sig {
            let both: Vec<usize> = use_.iter().copied().filter(|&i| ps[i].is_some()).collect();
            if both.len() as i64 >= min_names {
                let a: Vec<f64> = both.iter().map(|&i| s_now[i].unwrap()).collect();
                let c: Vec<f64> = both.iter().map(|&i| ps[i].unwrap()).collect();
                st.rank_ac[m] = spearman(&a, &c)?;
            }
        }
        prev_top = Some(top);
        prev_bot = Some(bot);
        prev_sig = Some(s_now);
    }
    Ok(st)
}

/// factorbench.factor_stats(sig, rets, q, min_names), or None to decline (see the module doc).
#[pyfunction]
fn factorbench_stats<'py>(py: Python<'py>, sig: &Bound<'py, PyAny>, rets: &Bound<'py, PyAny>, q: &Bound<'py, PyAny>,
                          min_names: &Bound<'py, PyAny>) -> PyResult<Option<Bound<'py, PyDict>>> {
    let Some(q) = exact_int(q) else { return Ok(None) };
    if !(1..=10_000).contains(&q) {
        return Ok(None);
    }
    let Some(min_names) = exact_int(min_names) else { return Ok(None) };
    let Some(sig_rows) = seq_items(sig) else { return Ok(None) };
    let mut sv: Vec<Vec<Option<f64>>> = Vec::with_capacity(sig_rows.len());
    for r in &sig_rows {
        let Some(v) = opt_floats(r) else { return Ok(None) };
        if !sv.is_empty() && v.len() != sv[0].len() {
            return Ok(None);
        }
        sv.push(v);
    }
    let width = sv.first().map_or(0, |r| r.len());
    let Some(hs) = seq_items(rets) else { return Ok(None) };
    if hs.is_empty() {
        return Ok(None);
    }
    let mut rv: Vec<Vec<Vec<Option<f64>>>> = Vec::with_capacity(hs.len());
    for h in &hs {
        let Some(ms) = seq_items(h) else { return Ok(None) };
        if ms.len() != sv.len() {
            return Ok(None);
        }
        let mut hv = Vec::with_capacity(ms.len());
        for mm in &ms {
            let Some(v) = opt_floats(mm) else { return Ok(None) };
            if v.len() != width {
                return Ok(None);
            }
            hv.push(v);
        }
        rv.push(hv);
    }
    let Ok(st) = py.detach(|| stats_core(&sv, &rv, q as usize, min_names)) else { return Ok(None) };
    let o = PyDict::new(py);
    o.set_item("ic", st.ic)?;
    o.set_item("n", st.n)?;
    o.set_item("qret", st.qret)?;
    o.set_item("turn_top", st.turn_top)?;
    o.set_item("turn_bot", st.turn_bot)?;
    o.set_item("rank_ac", st.rank_ac)?;
    Ok(Some(o))
}

pub(crate) fn register(m: &Bound<'_, PyModule>) -> PyResult<()> {
    m.add_function(wrap_pyfunction!(factorbench_stats, m)?)?;
    Ok(())
}
