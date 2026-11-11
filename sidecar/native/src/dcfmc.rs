//! Kernels of `personalbb_worker/dcfmc.py`: the per-draw valuation (`Base.value`), the whole Monte Carlo loop of
//! `simulate` (draws with the twin of `random.Random(seed)`, valuation, accept/reject counts) and the distribution
//! summary (percentiles, histogram, shares of draws). Mean and σ of the draws stay in Python (`statistics.fmean` /
//! `statistics.stdev` are computed exactly, not in float arithmetic).
//!
//! The valuation is the engine of `dcf.rs` (one copy of the arithmetic). Built without the `dcf` feature, that file
//! is compiled in here privately.

use pyo3::prelude::*;

use crate::pyrand::PyRandom;

#[cfg(feature = "dcf")]
use crate::dcf as engine;
#[cfg(not(feature = "dcf"))]
#[path = "dcf.rs"]
#[allow(dead_code)]
mod engine;

use engine::{bridge, fcff_value, project_into, CtxArgs, Fallback, Fcff, Row, R};

const WACC_G_MIN: f64 = 0.5;
/// Keys of dcfmc.REASONS, in order.
const REASONS: [&str; 5] = ["wacc_nonpositive", "wacc_le_g", "revenue_nonpositive", "no_value", "non_finite"];

/// `dcfmc.Base._native_args()`: (ctx as for dcf, drivers in % in DRIVERS order, wacc, g, exit, method == "gordon").
type BaseArgs = (CtxArgs, Vec<Vec<f64>>, f64, f64, Option<f64>, bool);

struct Base {
    c: Fcff,
    drv: Vec<Vec<f64>>,
    wacc: f64,
    g: f64,
    exit: Option<f64>,
    gordon_tv: bool,
}

/// Scratch buffers of one valuation (reused across draws).
#[derive(Default)]
struct Scratch {
    d: [Vec<f64>; 6],
    rows: Vec<Row>,
}

impl Base {
    fn from_args(a: BaseArgs) -> R<Self> {
        let (ctx, drv, wacc, g, exit, gordon_tv) = a;
        let c = Fcff::from_args(ctx);
        // dcf.project indexes every driver up to n (and nwc[0] without nwc0): IndexError outside the try in Python.
        if drv.len() != 6 || drv.iter().any(|d| d.len() < c.n) || (c.nwc0.is_none() && drv[4].is_empty()) {
            return Err(Fallback);
        }
        Ok(Base { c, drv, wacc, g, exit, gordon_tv })
    }

    /// Twin of `dcfmc.Base._value(dg, dm, fc, dw, dgt)`: Ok(per share) or Err(index into REASONS).
    fn value(&self, dg: f64, dm: f64, fc: f64, dw: f64, dgt: f64, s: &mut Scratch) -> R<Result<f64, usize>> {
        let (w, gg) = (self.wacc + dw, self.g + dgt);
        if w <= 0.0 {
            return Ok(Err(0));
        }
        if self.gordon_tv && w <= gg + WACC_G_MIN {
            return Ok(Err(1));
        }
        let fill = |out: &mut Vec<f64>, src: &[f64], f: &dyn Fn(f64) -> f64| {
            out.clear();
            out.extend(src.iter().map(|&v| f(v)));
        };
        fill(&mut s.d[0], &self.drv[0], &|v| (v + dg) / 100.0);
        fill(&mut s.d[1], &self.drv[1], &|v| (v + dm) / 100.0);
        fill(&mut s.d[2], &self.drv[2], &|v| v / 100.0);
        fill(&mut s.d[3], &self.drv[3], &|v| (v * fc) / 100.0);
        fill(&mut s.d[4], &self.drv[4], &|v| v / 100.0);
        fill(&mut s.d[5], &self.drv[5], &|v| v / 100.0);
        let d = [&s.d[0][..], &s.d[1][..], &s.d[2][..], &s.d[3][..], &s.d[4][..], &s.d[5][..]];
        project_into(&mut s.rows, self.c.rev0, self.c.nwc0, d, self.c.n)?;
        if s.rows.iter().any(|r| r.revenue <= 0.0) {
            return Ok(Err(2));
        }
        // Inside Python's try: an arithmetic error would be "non_finite", but none is reachable with w > 0 (the
        // discount base 1 + w/100 is ≥ 1); whatever falls back here is left to Python as a whole.
        let v = fcff_value(&s.rows, w / 100.0, gg / 100.0, self.exit, &self.c.timing, self.c.mid, self.gordon_tv, None)?;
        let ps = bridge(v.ev, self.c.net_debt, self.c.minorities, self.c.nonop, self.c.shares, self.c.price).1;
        Ok(match ps {
            None => Err(3),
            Some(p) if !p.is_finite() => Err(4),
            Some(p) => Ok(p),
        })
    }
}

/// `math.exp(x)`: Fallback where CPython raises (OverflowError for a finite x whose exp overflows).
#[inline]
fn py_exp(x: f64) -> R<f64> {
    let r = x.exp();
    if (r.is_nan() && !x.is_nan()) || (r.is_infinite() && x.is_finite()) {
        return Err(Fallback);
    }
    Ok(r)
}

/// dcfmc.Base(out)._value(dg, dm, fc, dw, dgt) -> (per share, None) or (None, reason); None outside the domain.
#[pyfunction]
#[allow(clippy::too_many_arguments)]
fn dcfmc_value(base: BaseArgs, dg: f64, dm: f64, fc: f64, dw: f64, dgt: f64)
               -> Option<(Option<f64>, Option<&'static str>)> {
    let b = Base::from_args(base).ok()?;
    match b.value(dg, dm, fc, dw, dgt, &mut Scratch::default()).ok()? {
        Ok(v) => Some((Some(v), None)),
        Err(k) => Some((None, Some(REASONS[k]))),
    }
}

fn draws(b: &Base, n: usize, seed: i128, sd: [f64; 5], use_g: bool) -> R<(Vec<f64>, [u64; 5])> {
    let mut rng = PyRandom::new(seed);
    let mut s = Scratch::default();
    let (mut vals, mut rej) = (Vec::with_capacity(n), [0u64; 5]);
    for _ in 0..n {
        let dg = rng.gauss(0.0, sd[0]);
        let dm = rng.gauss(0.0, sd[1]);
        let fc = py_exp(rng.gauss(0.0, sd[2]))?;
        let dw = rng.gauss(0.0, sd[3]);
        let dgt = if use_g { rng.gauss(0.0, sd[4]) } else { 0.0 };
        if !use_g {
            rng.gauss(0.0, 1.0);
        }
        match b.value(dg, dm, fc, dw, dgt, &mut s)? {
            Ok(v) => vals.push(v),
            Err(k) => rej[k] += 1,
        }
    }
    Ok((vals, rej))
}

/// dcfmc._draws(base, n, seed, sds, use_g) -> (valid per-share values in draw order, rejection counts in REASONS
/// order), or None outside the domain. `sd` = the σ of growth, margin, capex, wacc, g.
#[pyfunction]
fn dcfmc_simulate(py: Python<'_>, base: BaseArgs, n: usize, seed: i128, sd: [f64; 5], use_g: bool)
                  -> Option<(Vec<f64>, [u64; 5])> {
    let b = Base::from_args(base).ok()?;
    py.detach(move || draws(&b, n, seed, sd, use_g).ok())
}

/// Twin of `dcfmc.percentile(sorted_xs, p)` (None for an empty list, where Python raises IndexError).
fn percentile(xs: &[f64], p: f64) -> Option<f64> {
    if xs.is_empty() {
        return None;
    }
    let len = xs.len();
    let k = ((len - 1) as f64) * p / 100.0;
    let lo_f = k.floor();
    if !lo_f.is_finite() || lo_f < 0.0 || lo_f >= len as f64 {
        return None; // OverflowError / IndexError (or Python's negative indexing): leave it to Python
    }
    let lo = lo_f as usize;
    let hi = (lo + 1).min(len - 1);
    Some(xs[lo] + (xs[hi] - xs[lo]) * (k - lo as f64))
}

/// dcfmc.percentile(sorted_xs, p), or None where Python raises.
#[pyfunction]
fn dcfmc_percentile(sorted_xs: Vec<f64>, p: f64) -> Option<f64> {
    percentile(&sorted_xs, p)
}

const BINS: usize = 40;
const PCTS: [f64; 7] = [5.0, 10.0, 25.0, 50.0, 75.0, 90.0, 95.0];

/// (share ≤ 0, percentiles, histogram (edges, counts, under, over), prob above price, upside percentiles).
type Summary = (f64, Vec<f64>, (Vec<f64>, Vec<u64>, u64, u64), Option<f64>, Option<Vec<f64>>);

fn summary(xs: &[f64], price: Option<f64>) -> Option<Summary> {
    let valid = xs.len();
    if valid < 2 {
        return None;
    }
    let share_np = (xs.iter().filter(|&&x| x <= 0.0).count() as f64) / (valid as f64);
    let pcts = PCTS.iter().map(|&p| percentile(xs, p)).collect::<Option<Vec<f64>>>()?;
    let (lo, hi) = (percentile(xs, 1.0)?, percentile(xs, 99.0)?);
    let hist = if hi > lo {
        let w = (hi - lo) / BINS as f64;
        if w == 0.0 {
            return None; // ZeroDivisionError in Python
        }
        let (mut counts, mut under, mut over) = (vec![0u64; BINS], 0u64, 0u64);
        for &x in xs {
            if x < lo {
                under += 1;
            } else if x > hi {
                over += 1;
            } else {
                let q = (x - lo) / w;
                if !q.is_finite() {
                    return None; // int(inf): OverflowError
                }
                counts[((q.trunc()) as usize).min(BINS - 1)] += 1;
            }
        }
        ((0..=BINS).map(|i| lo + w * i as f64).collect(), counts, under, over)
    } else {
        (vec![lo, hi], vec![valid as u64], 0, 0)
    };
    let (prob, ups) = match price {
        Some(p) if p != 0.0 => {
            let prob = (xs.iter().filter(|&&x| x > p).count() as f64) / (valid as f64);
            let ups = PCTS.iter().map(|&q| percentile(xs, q).map(|v| (v / p - 1.0) * 100.0)).collect::<Option<Vec<f64>>>()?;
            (Some(prob), Some(ups))
        }
        _ => (None, None),
    };
    Some((share_np, pcts, hist, prob, ups))
}

/// dcfmc._summary(sorted_xs, price) pieces: (share_nonpositive, [p5…p95], (edges, counts, under, over),
/// prob_above_price, upside [p5…p95]), or None (fewer than 2 values, or where Python raises).
#[pyfunction]
fn dcfmc_summary(py: Python<'_>, sorted_xs: Vec<f64>, price: Option<f64>) -> Option<Summary> {
    py.detach(move || summary(&sorted_xs, price))
}

/// Adds this file's kernels to the extension module.
pub(crate) fn register(m: &Bound<'_, PyModule>) -> PyResult<()> {
    m.add_function(wrap_pyfunction!(dcfmc_value, m)?)?;
    m.add_function(wrap_pyfunction!(dcfmc_simulate, m)?)?;
    m.add_function(wrap_pyfunction!(dcfmc_percentile, m)?)?;
    m.add_function(wrap_pyfunction!(dcfmc_summary, m)?)?;
    Ok(())
}
