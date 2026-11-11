//! Kernels of `personalbb_worker/perfstats.py`: summary, drawdowns, monthly and rolling, each the bit-identical
//! twin of the Python reference of the same name (`perfstats._summary_py`, …).
//!
//! Every kernel returns `None` when its inputs leave the domain it twins exactly, and the Python wrapper then runs
//! the reference instead (so the result, or the exception, is Python's own):
//!   * a sequence that is not an exact list / tuple, an element that is neither an exact float nor an exact int
//!     below 2**53 in magnitude (bench / rf may also hold None), `len(dates) != len(values)`;
//!   * a date that is not a strict `YYYY-MM-DD` str (`date.fromisoformat` accepts more; `d[:7]` keys assume it);
//!   * a NaN that would reach `sorted()` (the quantiles) or the drawdown sort: CPython's sort order with NaN is not
//!     reproduced here;
//!   * a negative base raised to a fractional power (Python returns a complex number);
//!   * `periods` not an exact int / float ≥ 0, `window` not an exact int ≥ 1.
//! Inside that domain the arithmetic follows the Python expressions in order (so the first exception is the same):
//! `sum()` is `py_sum`, `x ** y` is `fpow` (CPython `float_pow`, OverflowError included), `/` raises
//! ZeroDivisionError, `max` / `min` keep the first of equal items and Python's NaN rules.

use std::collections::HashMap;
use std::hint::black_box;

use pyo3::exceptions::{PyOverflowError, PyZeroDivisionError};
use pyo3::prelude::*;
use pyo3::types::{PyDict, PyFloat, PyInt, PyList, PyString, PyTuple};

use crate::pyfloat::py_sum;

// ------------------------------------------------------------------ CPython float semantics used here

/// Why a kernel stops: a Python exception to raise, or `Fallback` (hand the call to the Python reference).
#[derive(Debug, Clone, Copy, PartialEq)]
enum Fail {
    ZeroDiv,
    ZeroPow,
    Overflow,
    Fallback,
}

type R<T> = Result<T, Fail>;

impl From<Fail> for PyErr {
    fn from(f: Fail) -> PyErr {
        match f {
            Fail::ZeroDiv => PyZeroDivisionError::new_err("float division by zero"),
            Fail::ZeroPow => PyZeroDivisionError::new_err("0.0 cannot be raised to a negative power"),
            Fail::Overflow => PyOverflowError::new_err((34, "Result too large")),
            Fail::Fallback => unreachable!("Fallback is handled by the kernels"),
        }
    }
}

#[inline]
fn div(a: f64, b: f64) -> R<f64> {
    if b == 0.0 {
        return Err(Fail::ZeroDiv);
    }
    Ok(a / b)
}

/// CPython's DOUBLE_IS_ODD_INTEGER.
#[inline]
fn is_odd_int(x: f64) -> bool {
    x.abs() % 2.0 == 1.0
}

/// CPython 3.12 `float_pow(iv, iw)` (floatobject.c): the special cases, then the C library `pow`; an infinite
/// result from finite operands is OverflowError (34, 'Result too large'). A negative base with a fractional
/// exponent (a complex result in Python) is `Fallback`.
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

/// `sum()` of a generator whose items may raise: stops at the first error, like Python.
fn try_sum<I: Iterator<Item = R<f64>>>(it: I) -> R<f64> {
    let mut err = None;
    let s = py_sum(it.map_while(|r| match r {
        Ok(v) => Some(v),
        Err(e) => {
            err = Some(e);
            None
        }
    }));
    match err {
        Some(e) => Err(e),
        None => Ok(s),
    }
}

/// Python `min(a, b)`: `b` only when `b < a`.
#[inline]
fn pmin2(a: f64, b: f64) -> f64 {
    if b < a { b } else { a }
}

/// Python `max(xs)` over a non-empty sequence of floats.
fn list_max(xs: &[f64]) -> f64 {
    let mut m = xs[0];
    for &x in &xs[1..] {
        if x > m {
            m = x;
        }
    }
    m
}

/// Python `min(xs)` over a non-empty sequence of floats.
fn list_min(xs: &[f64]) -> f64 {
    let mut m = xs[0];
    for &x in &xs[1..] {
        if x < m {
            m = x;
        }
    }
    m
}

/// Python truthiness of an optional float (None and ±0.0 are false, NaN is true).
#[inline]
fn truthy(x: Option<f64>) -> bool {
    matches!(x, Some(v) if v != 0.0)
}

// ------------------------------------------------------------------ the Python helpers, one by one

/// `_rets(values)`.
fn rets(v: &[f64]) -> Vec<f64> {
    v.windows(2).filter(|w| w[0] != 0.0).map(|w| w[1] / w[0] - 1.0).collect()
}

/// `_mean(x)`.
fn mean(x: &[f64]) -> Option<f64> {
    if x.is_empty() {
        return None;
    }
    Some(py_sum(x.iter().copied()) / x.len() as f64)
}

/// `_std(x)` (sample standard deviation).
fn std(x: &[f64]) -> R<Option<f64>> {
    if x.len() < 2 {
        return Ok(None);
    }
    let m = py_sum(x.iter().copied()) / x.len() as f64;
    let s = try_sum(x.iter().map(|&v| fpow(v - m, 2.0)))?;
    Ok(Some((s / (x.len() - 1) as f64).sqrt()))
}

/// `_quantile(x, q)` (linear interpolation on the sorted values); `Fallback` when a NaN would be sorted.
fn quantile(x: &[f64], q: f64) -> R<Option<f64>> {
    if x.is_empty() {
        return Ok(None);
    }
    if x.iter().any(|v| v.is_nan()) {
        return Err(Fail::Fallback);
    }
    let mut s = x.to_vec();
    // stable, like list.sort: without NaN the partial order is total, so the result is the same permutation
    s.sort_by(|a, b| a.partial_cmp(b).unwrap());
    let k = (s.len() - 1) as f64 * q;
    let (lo, hi) = (k.floor(), k.ceil());
    let (a, b) = (s[lo as usize], s[hi as usize]);
    Ok(Some(a + (b - a) * (k - lo)))
}

/// `_moments(x)`: (skew, excess kurtosis).
fn moments(x: &[f64]) -> R<(Option<f64>, Option<f64>)> {
    let n = x.len();
    if n < 4 {
        return Ok((None, None));
    }
    let nf = n as f64;
    let m = py_sum(x.iter().copied()) / nf;
    let m2 = try_sum(x.iter().map(|&v| fpow(v - m, 2.0)))? / nf;
    if m2 <= 0.0 {
        return Ok((None, None));
    }
    let m3 = try_sum(x.iter().map(|&v| fpow(v - m, 3.0)))? / nf;
    let m4 = try_sum(x.iter().map(|&v| fpow(v - m, 4.0)))? / nf;
    let skew = div(m3, fpow(m2, 1.5)?)?;
    let kurt = div(m4, fpow(m2, 2.0)?)? - 3.0;
    Ok((Some(skew), Some(kurt)))
}

/// `_compound(x)`.
fn compound<I: Iterator<Item = f64>>(x: I) -> f64 {
    let mut p = 1.0;
    for r in x {
        p *= 1.0 + r;
    }
    p - 1.0
}

/// `_dd_series(values)`.
fn dd_series(v: &[f64]) -> Vec<f64> {
    let mut peak = f64::NEG_INFINITY;
    v.iter()
        .map(|&x| {
            if x > peak {
                peak = x; // max(peak, v)
            }
            if peak > 0.0 { x / peak - 1.0 } else { 0.0 }
        })
        .collect()
}

/// `_period_returns(dates, values, key)`: (key, return) in first-appearance order of the keys.
fn period_returns(keys: &[u32], v: &[f64]) -> Vec<(u32, f64)> {
    let mut slot: HashMap<u32, usize> = HashMap::new();
    let mut order: Vec<(u32, f64)> = Vec::new(); // (key, last value)
    for (&k, &x) in keys.iter().zip(v) {
        match slot.get(&k) {
            Some(&i) => order[i].1 = x,
            None => {
                slot.insert(k, order.len());
                order.push((k, x));
            }
        }
    }
    let mut out = Vec::with_capacity(order.len());
    let mut prev = v.first().copied();
    for &(k, last) in &order {
        if truthy(prev) {
            out.push((k, last / prev.unwrap() - 1.0));
        }
        prev = Some(last);
    }
    out
}

/// One drawdown episode: peak index, trough index, recovery index, depth, days.
#[derive(Clone, Copy)]
struct Episode {
    p: usize,
    t: usize,
    e: Option<usize>,
    depth: f64,
    days: i64,
}

/// `drawdowns(dates, values)` before `[:top]`: the episodes sorted by depth (stable).
fn drawdown_episodes(ords: &[i64], v: &[f64]) -> R<Vec<Episode>> {
    let mut raw: Vec<(usize, usize, Option<usize>)> = Vec::new();
    let (mut peak_i, mut trough_i, mut in_dd) = (0usize, 0usize, false);
    let mut peak = if v.is_empty() { 0.0 } else { v[0] };
    for (i, &x) in v.iter().enumerate() {
        if x >= peak {
            if in_dd {
                raw.push((peak_i, trough_i, Some(i)));
                in_dd = false;
            }
            peak = x;
            peak_i = i;
            trough_i = i;
        } else {
            in_dd = true;
            if x < v[trough_i] {
                trough_i = i;
            }
        }
    }
    if in_dd {
        raw.push((peak_i, trough_i, None));
    }
    let last = ords.len().wrapping_sub(1);
    let mut out = Vec::with_capacity(raw.len());
    for (p, t, e) in raw {
        // a zero peak: Python's message depends on int/float operands ("division by zero" for two ints), so the
        // reference raises it
        let depth = div(v[t], v[p]).map_err(|_| Fail::Fallback)? - 1.0;
        let days = ords[e.unwrap_or(last)] - ords[p];
        out.push(Episode { p, t, e, depth, days });
    }
    if out.len() > 1 && out.iter().any(|ep| ep.depth.is_nan()) {
        return Err(Fail::Fallback);
    }
    out.sort_by(|a, b| a.depth.partial_cmp(&b.depth).unwrap());
    Ok(out)
}

// ------------------------------------------------------------------ summary

struct Bench {
    beta: Option<f64>,
    alpha: Option<f64>,
    corr: Option<f64>,
    r2: Option<f64>,
    te: Option<f64>,
    ir: Option<f64>,
    upc: Option<f64>,
    dnc: Option<f64>,
    bench_total: Option<f64>,
}

struct Summary {
    days: i64,
    total: f64,
    cagr: Option<f64>,
    vol: Option<f64>,
    sharpe: Option<f64>,
    sortino: Option<f64>,
    calmar: Option<f64>,
    omega: Option<f64>,
    mdd: f64,
    avg_dd: Option<f64>,
    longest: i64,
    ulcer: f64,
    upi: Option<f64>,
    skew: Option<f64>,
    kurt: Option<f64>,
    var95: Option<f64>,
    cvar95: Option<f64>,
    tail_ratio: Option<f64>,
    best_day: f64,
    worst_day: f64,
    best_month: Option<f64>,
    worst_month: Option<f64>,
    best_year: Option<f64>,
    worst_year: Option<f64>,
    win_rate: Option<f64>,
    win_rate_month: Option<f64>,
    avg_win: Option<f64>,
    avg_loss: Option<f64>,
    payoff: Option<f64>,
    gain_to_pain: Option<f64>,
    recovery: Option<f64>,
    bench: Option<Bench>,
}

fn opt_max(xs: &[f64]) -> Option<f64> {
    if xs.is_empty() { None } else { Some(list_max(xs)) }
}

fn opt_min(xs: &[f64]) -> Option<f64> {
    if xs.is_empty() { None } else { Some(list_min(xs)) }
}

/// Twin of `perfstats._summary_py` after its "série curta demais" guard (n ≥ 2, values[0] truthy).
fn summary_core(d: &Dates, v: &[f64], rf_index: Option<&[f64]>, bench: Option<&[Option<f64>]>, periods: f64)
                -> R<Summary> {
    let n = v.len();
    let sqrt_p = periods.sqrt();
    let r = rets(v);
    let rf = match rf_index {
        Some(x) if x.len() == n => rets(x),
        _ => vec![0.0; r.len()],
    };
    let ex: Vec<f64> = r.iter().zip(&rf).map(|(a, b)| a - b).collect();
    let days = d.ord[n - 1] - d.ord[0];
    let total = v[n - 1] / v[0] - 1.0;
    let cagr = if days > 0 && v[n - 1] > 0.0 {
        Some(fpow(v[n - 1] / v[0], 365.25 / days as f64)? - 1.0)
    } else {
        None
    };
    let sd = std(&r)?;
    let vol = sd.map(|s| s * sqrt_p);
    let sd_ex = std(&ex)?;
    let sharpe = if truthy(sd_ex) { Some(mean(&ex).unwrap() / sd_ex.unwrap() * sqrt_p) } else { None };
    let down = if ex.is_empty() {
        0.0
    } else {
        (try_sum(ex.iter().map(|&x| fpow(pmin2(x, 0.0), 2.0)))? / ex.len() as f64).sqrt()
    };
    let sortino = if down > 0.0 { Some(mean(&ex).unwrap() / down * sqrt_p) } else { None };
    let dd = dd_series(v);
    let mdd = list_min(&dd);
    let calmar = match cagr {
        Some(c) if mdd < 0.0 => Some(c / mdd.abs()),
        _ => None,
    };
    let gains = py_sum(r.iter().copied().filter(|&x| x > 0.0));
    let losses = -py_sum(r.iter().copied().filter(|&x| x < 0.0));
    let omega = if losses > 0.0 { Some(gains / losses) } else { None };
    let ulcer = (try_sum(dd.iter().map(|&x| fpow(x * 100.0, 2.0)))? / dd.len() as f64).sqrt();
    let upi = match cagr {
        // (cagr or 0) * 100 / ulcer: a zero cagr (either sign) becomes the int 0, so the result is +0.0
        Some(c) if ulcer > 0.0 => Some((if c == 0.0 { 0.0 } else { c }) * 100.0 / ulcer),
        _ => None,
    };
    let (skew, kurt) = moments(&r)?;
    let p95 = quantile(&r, 0.95)?;
    let p5 = quantile(&r, 0.05)?;
    let tail: Vec<f64> = match p5 {
        Some(p) => r.iter().copied().filter(|&x| x <= p).collect(),
        None => Vec::new(),
    };
    let cvar95 = mean(&tail);
    let tail_ratio = if truthy(p5) { Some((p95.unwrap() / p5.unwrap()).abs()) } else { None };
    let wins: Vec<f64> = r.iter().copied().filter(|&x| x > 0.0).collect();
    let loss: Vec<f64> = r.iter().copied().filter(|&x| x < 0.0).collect();
    let payoff = if !wins.is_empty() && !loss.is_empty() {
        Some(div(mean(&wins).unwrap(), mean(&loss).unwrap().abs())?)
    } else {
        None
    };
    let monthly_r: Vec<f64> = period_returns(&d.ym, v).into_iter().map(|(_, x)| x).collect();
    let yearly_r: Vec<f64> = period_returns(&d.y, v).into_iter().map(|(_, x)| x).collect();
    let mut eps = drawdown_episodes(&d.ord, v)?;
    eps.truncate(1000);
    let depths: Vec<f64> = eps.iter().map(|e| e.depth).collect();
    let bench_out = match bench {
        Some(b) if b.len() == n => bench_stats(&r, b, periods, sqrt_p)?,
        _ => None,
    };
    Ok(Summary {
        days,
        total,
        cagr,
        vol,
        sharpe,
        sortino,
        calmar,
        omega,
        mdd,
        avg_dd: mean(&depths),
        longest: eps.iter().map(|e| e.days).max().unwrap_or(0),
        ulcer,
        upi,
        skew,
        kurt,
        var95: p5,
        cvar95,
        tail_ratio,
        best_day: list_max(&r),
        worst_day: list_min(&r),
        best_month: opt_max(&monthly_r),
        worst_month: opt_min(&monthly_r),
        best_year: opt_max(&yearly_r),
        worst_year: opt_min(&yearly_r),
        win_rate: if r.is_empty() { None } else { Some(wins.len() as f64 / r.len() as f64) },
        win_rate_month: if monthly_r.is_empty() {
            None
        } else {
            Some(monthly_r.iter().filter(|&&x| x > 0.0).count() as f64 / monthly_r.len() as f64)
        },
        avg_win: mean(&wins),
        avg_loss: mean(&loss),
        payoff,
        gain_to_pain: if losses > 0.0 { Some(py_sum(r.iter().copied()) / losses) } else { None },
        recovery: if mdd < 0.0 { Some(total / mdd.abs()) } else { None },
        bench: bench_out,
    })
}

/// The benchmark block of `_summary_py` (`bench` has n items); None when there are ≤ 2 usable pairs.
fn bench_stats(r: &[f64], bench: &[Option<f64>], periods: f64, sqrt_p: f64) -> R<Option<Bench>> {
    // zip(rets, bench, bench[1:]) if b1 and b2
    let mut pairs: Vec<(f64, f64)> = Vec::new();
    for (i, &a) in r.iter().enumerate() {
        let (b1, b2) = (bench[i], bench[i + 1]);
        if truthy(b1) && truthy(b2) {
            pairs.push((a, b2.unwrap() / b1.unwrap() - 1.0));
        }
    }
    if pairs.len() <= 2 {
        return Ok(None);
    }
    let rs: Vec<f64> = pairs.iter().map(|p| p.0).collect();
    let bs: Vec<f64> = pairs.iter().map(|p| p.1).collect();
    let mb = mean(&bs).unwrap();
    let mr = mean(&rs).unwrap();
    let cov = py_sum(pairs.iter().map(|&(a, b)| (a - mr) * (b - mb))) / (pairs.len() - 1) as f64;
    let vb = std(&bs)?;
    let beta = if truthy(vb) { Some(div(cov, fpow(vb.unwrap(), 2.0)?)?) } else { None };
    let corr = if truthy(vb) && truthy(std(&rs)?) {
        Some(div(cov, std(&rs)?.unwrap() * vb.unwrap())?)
    } else {
        None
    };
    // (mr - (beta or 0) * mb) * periods: a zero beta (either sign) is the int 0, i.e. 0.0 * mb
    let alpha = beta.map(|b| (mr - (if b == 0.0 { 0.0 } else { b }) * mb) * periods);
    let diff: Vec<f64> = pairs.iter().map(|&(a, b)| a - b).collect();
    let sd_diff = std(&diff)?;
    let te = if truthy(sd_diff) { Some(std(&diff)?.unwrap() * sqrt_p) } else { None };
    let ir = if truthy(te) { Some(div(mean(&diff).unwrap() * periods, te.unwrap())?) } else { None };
    let up: Vec<(f64, f64)> = pairs.iter().copied().filter(|p| p.1 > 0.0).collect();
    let dn: Vec<(f64, f64)> = pairs.iter().copied().filter(|p| p.1 < 0.0).collect();
    let capture = |xs: &[(f64, f64)]| -> R<Option<f64>> {
        let den = compound(xs.iter().map(|p| p.1));
        if !xs.is_empty() && den != 0.0 {
            Ok(Some(div(compound(xs.iter().map(|p| p.0)), den)?))
        } else {
            Ok(None)
        }
    };
    let upc = capture(&up)?;
    let dnc = capture(&dn)?;
    let first = bench.iter().position(|&b| truthy(b));
    let last = bench.iter().rposition(|&b| truthy(b));
    let bench_total = match (first, last) {
        (Some(f), Some(l)) => Some(bench[l].unwrap() / bench[f].unwrap() - 1.0),
        _ => None,
    };
    Ok(Some(Bench {
        beta,
        alpha,
        corr,
        r2: corr.map(|c| c * c),
        te,
        ir,
        upc,
        dnc,
        bench_total,
    }))
}

// ------------------------------------------------------------------ rolling

struct Rolling {
    idx: Vec<usize>,
    sharpe: Vec<Option<f64>>,
    vol: Vec<Option<f64>>,
    beta: Option<Vec<Option<f64>>>,
}

/// Twin of `perfstats._rolling_py` (window ≥ 1).
fn rolling_core(v: &[f64], window: usize, bench: Option<&[Option<f64>]>, periods: f64) -> R<Rolling> {
    let r = rets(v);
    let sqrt_p = periods.sqrt();
    let b: Option<Vec<Option<f64>>> = match bench {
        Some(bb) if !bb.is_empty() && bb.len() == v.len() => Some(
            bb.windows(2)
                .map(|w| if truthy(w[0]) && truthy(w[1]) { Some(w[1].unwrap() / w[0].unwrap() - 1.0) } else { None })
                .collect(),
        ),
        _ => None,
    };
    let mut out = Rolling {
        idx: Vec::new(),
        sharpe: Vec::new(),
        vol: Vec::new(),
        beta: match &b {
            Some(x) if !x.is_empty() => Some(Vec::new()),
            _ => None,
        },
    };
    let mut pr: Vec<(f64, f64)> = Vec::with_capacity(window);
    let mut ys: Vec<f64> = Vec::with_capacity(window);
    let mut xs: Vec<f64> = Vec::with_capacity(window);
    for i in window..=r.len() {
        let w = &r[i - window..i];
        let sd = std(w)?;
        out.idx.push(i);
        out.vol.push(if truthy(sd) { Some(sd.unwrap() * sqrt_p) } else { None });
        out.sharpe.push(if truthy(sd) { Some(mean(w).unwrap() / sd.unwrap() * sqrt_p) } else { None });
        if let Some(bv) = &b {
            pr.clear();
            for (&x, &y) in w.iter().zip(&bv[i - window..i]) {
                if let Some(y) = y {
                    pr.push((x, y));
                }
            }
            ys.clear();
            ys.extend(pr.iter().map(|p| p.1));
            let vy = std(&ys)?;
            let beta = if pr.len() > 2 && truthy(vy) {
                xs.clear();
                xs.extend(pr.iter().map(|p| p.0));
                let (mx, my) = (mean(&xs).unwrap(), mean(&ys).unwrap());
                let num = py_sum(pr.iter().map(|&(x, y)| (x - mx) * (y - my))) / (pr.len() - 1) as f64;
                Some(div(num, fpow(vy.unwrap(), 2.0)?)?)
            } else {
                None
            };
            // `out["beta"]` is a list whenever b is a non-empty list, which it is once the loop runs
            if let Some(ob) = out.beta.as_mut() {
                ob.push(beta);
            }
        }
    }
    Ok(out)
}

// ------------------------------------------------------------------ inputs

/// Items of an exact list or tuple; None for anything else.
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

/// An exact float, or an exact int with |v| < 2**53 (exactly representable: CPython's int/int true division and
/// int-float comparisons then agree with the float ones).
fn num(o: &Bound<'_, PyAny>) -> Option<f64> {
    if let Ok(f) = o.cast_exact::<PyFloat>() {
        return Some(f.value());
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

/// Items that are numbers or None.
fn opt_floats(obj: &Bound<'_, PyAny>) -> Option<Vec<Option<f64>>> {
    seq_items(obj)?
        .iter()
        .map(|o| if o.is_none() { Some(None) } else { num(o).map(Some) })
        .collect()
}

/// An optional list argument: Python None → Some(None); a list/tuple of the right kind → Some(Some(..)); else None.
fn opt_arg<T>(obj: &Bound<'_, PyAny>, f: impl Fn(&Bound<'_, PyAny>) -> Option<T>) -> Option<Option<T>> {
    if obj.is_none() {
        return Some(None);
    }
    f(obj).map(Some)
}

/// `periods` as a float: an exact int (0 ≤ p < 2**53) or an exact float ≥ 0.
fn periods_arg(o: &Bound<'_, PyAny>) -> Option<f64> {
    let p = num(o)?;
    if p >= 0.0 { Some(p) } else { None }
}

/// Parsed dates: ordinal, year*100+month (the `d[:7]` key), year (the `d[:4]` key).
struct Dates {
    ord: Vec<i64>,
    ym: Vec<u32>,
    y: Vec<u32>,
}

/// A strict `YYYY-MM-DD` (what `date.fromisoformat` reads as a date, with `d[:7]` / `d[:4]` the month / year).
fn parse_iso(s: &str) -> Option<(i64, i64, i64)> {
    let b = s.as_bytes();
    if b.len() != 10 || b[4] != b'-' || b[7] != b'-' {
        return None;
    }
    let dig = |r: std::ops::Range<usize>| -> Option<i64> {
        let mut n = 0i64;
        for &c in &b[r] {
            if !c.is_ascii_digit() {
                return None;
            }
            n = n * 10 + i64::from(c - b'0');
        }
        Some(n)
    };
    let (y, m, d) = (dig(0..4)?, dig(5..7)?, dig(8..10)?);
    if y < 1 || !(1..=12).contains(&m) || d < 1 {
        return None;
    }
    let leap = y % 4 == 0 && (y % 100 != 0 || y % 400 == 0);
    let dim = [31, if leap { 29 } else { 28 }, 31, 30, 31, 30, 31, 31, 30, 31, 30, 31][(m - 1) as usize];
    if d > dim {
        return None;
    }
    Some((y, m, d))
}

fn ymd_ord(y: i64, m: i64, d: i64) -> i64 {
    const DBM: [i64; 13] = [0, 0, 31, 59, 90, 120, 151, 181, 212, 243, 273, 304, 334];
    let leap = y % 4 == 0 && (y % 100 != 0 || y % 400 == 0);
    let p = y - 1;
    p * 365 + p / 4 - p / 100 + p / 400 + DBM[m as usize] + i64::from(m > 2 && leap) + d
}

fn dates_arg(items: &[Bound<'_, PyAny>]) -> Option<Dates> {
    let mut out = Dates { ord: Vec::with_capacity(items.len()), ym: Vec::with_capacity(items.len()),
                          y: Vec::with_capacity(items.len()) };
    for o in items {
        let s = o.cast_exact::<PyString>().ok()?;
        let (y, m, d) = parse_iso(s.to_str().ok()?)?;
        out.ord.push(ymd_ord(y, m, d));
        out.ym.push((y * 100 + m) as u32);
        out.y.push(y as u32);
    }
    Some(out)
}

fn run<T>(r: R<T>) -> PyResult<Option<T>> {
    match r {
        Ok(v) => Ok(Some(v)),
        Err(Fail::Fallback) => Ok(None),
        Err(e) => Err(e.into()),
    }
}

// ------------------------------------------------------------------ exported kernels

/// perfstats._summary_py(dates, values, rf_index, bench, periods) for n ≥ 2 and values[0] truthy (the wrapper
/// returns the "série curta demais" dict itself); None = outside the twinned domain, run the Python reference.
#[pyfunction]
fn perfstats_summary<'py>(py: Python<'py>, dates: &Bound<'py, PyAny>, values: &Bound<'py, PyAny>,
                          rf_index: &Bound<'py, PyAny>, bench: &Bound<'py, PyAny>, periods: &Bound<'py, PyAny>)
                          -> PyResult<Option<Bound<'py, PyDict>>> {
    let Some(date_items) = seq_items(dates) else { return Ok(None) };
    let Some(v) = floats(values) else { return Ok(None) };
    if date_items.len() != v.len() || v.len() < 2 || v[0] == 0.0 {
        return Ok(None);
    }
    let Some(d) = dates_arg(&date_items) else { return Ok(None) };
    let Some(rf) = opt_arg(rf_index, floats) else { return Ok(None) };
    let Some(bv) = opt_arg(bench, opt_floats) else { return Ok(None) };
    let Some(p) = periods_arg(periods) else { return Ok(None) };
    let res = py.detach(|| summary_core(&d, &v, rf.as_deref(), bv.as_deref(), p));
    let Some(s) = run(res)? else { return Ok(None) };
    let n = v.len();
    let o = PyDict::new(py);
    o.set_item("start", &date_items[0])?;
    o.set_item("end", &date_items[n - 1])?;
    o.set_item("days", s.days)?;
    o.set_item("periods", periods)?;
    o.set_item("total", s.total)?;
    o.set_item("cagr", s.cagr)?;
    o.set_item("vol", s.vol)?;
    o.set_item("sharpe", s.sharpe)?;
    o.set_item("sortino", s.sortino)?;
    o.set_item("calmar", s.calmar)?;
    o.set_item("omega", s.omega)?;
    o.set_item("max_drawdown", s.mdd)?;
    o.set_item("avg_drawdown", s.avg_dd)?;
    o.set_item("longest_drawdown_days", s.longest)?;
    o.set_item("ulcer_index", s.ulcer)?;
    o.set_item("ulcer_performance", s.upi)?;
    o.set_item("skew", s.skew)?;
    o.set_item("kurtosis", s.kurt)?;
    o.set_item("var_95", s.var95)?;
    o.set_item("cvar_95", s.cvar95)?;
    o.set_item("tail_ratio", s.tail_ratio)?;
    o.set_item("best_day", s.best_day)?;
    o.set_item("worst_day", s.worst_day)?;
    o.set_item("best_month", s.best_month)?;
    o.set_item("worst_month", s.worst_month)?;
    o.set_item("best_year", s.best_year)?;
    o.set_item("worst_year", s.worst_year)?;
    o.set_item("win_rate", s.win_rate)?;
    o.set_item("win_rate_month", s.win_rate_month)?;
    o.set_item("avg_win", s.avg_win)?;
    o.set_item("avg_loss", s.avg_loss)?;
    o.set_item("payoff", s.payoff)?;
    o.set_item("profit_factor", s.omega)?;
    o.set_item("gain_to_pain", s.gain_to_pain)?;
    o.set_item("recovery_factor", s.recovery)?;
    if let Some(b) = s.bench {
        o.set_item("beta", b.beta)?;
        o.set_item("alpha", b.alpha)?;
        o.set_item("correlation", b.corr)?;
        o.set_item("r2", b.r2)?;
        o.set_item("tracking_error", b.te)?;
        o.set_item("information_ratio", b.ir)?;
        o.set_item("up_capture", b.upc)?;
        o.set_item("down_capture", b.dnc)?;
        o.set_item("bench_total", b.bench_total)?;
    }
    Ok(Some(o))
}

/// perfstats._drawdowns_py(dates, values, top) for -2**40 ≤ top ≤ 2**40 (the wrapper clamps); None = fallback.
#[pyfunction]
fn perfstats_drawdowns<'py>(py: Python<'py>, dates: &Bound<'py, PyAny>, values: &Bound<'py, PyAny>, top: i64)
                            -> PyResult<Option<Bound<'py, PyList>>> {
    let Some(date_items) = seq_items(dates) else { return Ok(None) };
    let Some(v) = floats(values) else { return Ok(None) };
    if date_items.len() != v.len() {
        return Ok(None);
    }
    let Some(d) = dates_arg(&date_items) else { return Ok(None) };
    let Some(eps) = run(py.detach(|| drawdown_episodes(&d.ord, &v)))? else { return Ok(None) };
    // out[:top]
    let len = eps.len() as i64;
    let stop = if top >= 0 { top.min(len) } else { (len + top).max(0) } as usize;
    let out = PyList::empty(py);
    for e in &eps[..stop] {
        let row = PyDict::new(py);
        row.set_item("start", &date_items[e.p])?;
        row.set_item("trough", &date_items[e.t])?;
        match e.e {
            Some(i) => row.set_item("end", &date_items[i])?,
            None => row.set_item("end", py.None())?,
        }
        row.set_item("depth", e.depth)?;
        row.set_item("days", e.days)?;
        out.append(row)?;
    }
    Ok(Some(out))
}

/// perfstats._monthly_py(dates, values); None = fallback.
#[pyfunction]
fn perfstats_monthly<'py>(py: Python<'py>, dates: &Bound<'py, PyAny>, values: &Bound<'py, PyAny>)
                          -> PyResult<Option<Bound<'py, PyList>>> {
    let Some(date_items) = seq_items(dates) else { return Ok(None) };
    let Some(v) = floats(values) else { return Ok(None) };
    if date_items.len() != v.len() {
        return Ok(None);
    }
    let Some(d) = dates_arg(&date_items) else { return Ok(None) };
    let m: HashMap<u32, f64> = period_returns(&d.ym, &v).into_iter().collect();
    let mut y = period_returns(&d.y, &v);
    y.sort_by_key(|&(k, _)| k); // sorted(y): 4-digit year strings sort like the numbers
    let out = PyList::empty(py);
    for (yr, total) in y {
        let row = PyDict::new(py);
        row.set_item("year", yr)?;
        let months: Vec<Option<f64>> = (1..=12).map(|k| m.get(&(yr * 100 + k)).copied()).collect();
        row.set_item("months", months)?;
        row.set_item("total", total)?;
        out.append(row)?;
    }
    Ok(Some(out))
}

/// perfstats._rolling_py(dates, values, window, bench, periods) for window ≥ 1; None = fallback.
#[pyfunction]
fn perfstats_rolling<'py>(py: Python<'py>, dates: &Bound<'py, PyAny>, values: &Bound<'py, PyAny>,
                          window: &Bound<'py, PyAny>, bench: &Bound<'py, PyAny>, periods: &Bound<'py, PyAny>)
                          -> PyResult<Option<Bound<'py, PyDict>>> {
    let Some(date_items) = seq_items(dates) else { return Ok(None) };
    let Some(v) = floats(values) else { return Ok(None) };
    if date_items.len() != v.len() || !window.is_exact_instance_of::<PyInt>() {
        return Ok(None);
    }
    let Ok(window) = window.extract::<i64>() else { return Ok(None) };
    if window < 1 {
        return Ok(None);
    }
    let Some(bv) = opt_arg(bench, opt_floats) else { return Ok(None) };
    let Some(p) = periods_arg(periods) else { return Ok(None) };
    let window = usize::try_from(window).unwrap_or(usize::MAX);
    let Some(ro) = run(py.detach(|| rolling_core(&v, window, bv.as_deref(), p)))? else { return Ok(None) };
    let o = PyDict::new(py);
    let ds = PyList::empty(py);
    for &i in &ro.idx {
        ds.append(&date_items[i])?;
    }
    o.set_item("dates", ds)?;
    o.set_item("sharpe", ro.sharpe)?;
    o.set_item("vol", ro.vol)?;
    o.set_item("beta", ro.beta)?;
    Ok(Some(o))
}

/// Adds this file's kernels to the extension module.
pub(crate) fn register(m: &Bound<'_, PyModule>) -> PyResult<()> {
    m.add_function(wrap_pyfunction!(perfstats_summary, m)?)?;
    m.add_function(wrap_pyfunction!(perfstats_drawdowns, m)?)?;
    m.add_function(wrap_pyfunction!(perfstats_monthly, m)?)?;
    m.add_function(wrap_pyfunction!(perfstats_rolling, m)?)?;
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn pow_special_cases() {
        assert_eq!(fpow(0.0, 2.0), Ok(0.0));
        assert_eq!(fpow(-0.0, 3.0).unwrap().to_bits(), (-0.0f64).to_bits());
        assert_eq!(fpow(-2.0, 3.0), Ok(-8.0));
        assert_eq!(fpow(-2.0, 0.5), Err(Fail::Fallback));
        assert_eq!(fpow(1e200, 2.0), Err(Fail::Overflow));
        assert_eq!(fpow(0.0, -1.0), Err(Fail::ZeroPow));
    }

    #[test]
    fn iso_dates() {
        assert_eq!(parse_iso("2024-02-29"), Some((2024, 2, 29)));
        assert_eq!(parse_iso("2023-02-29"), None);
        assert_eq!(parse_iso("20240229"), None);
        assert_eq!(ymd_ord(1, 1, 1), 1);
    }
}
