//! Kernels of `personalbb_worker/dcf.py`: the valuation engine (FCFF projection, discounting, terminal value,
//! EV-to-share bridge, residual income, Gordon DDM, the scan-and-bisect root finder) and the loops of `_eval_fcff`
//! / `_eval_rim` that re-run it many times (sensitivity grids, reverse-DCF solves). `dcfmc.rs` reuses the engine.
//!
//! Domain: every kernel returns None (or `(False, None)` for a solve) when the Python code would raise (an
//! IndexError, `0.0 ** -x`, a `**` overflow) or leave float arithmetic (a negative base to a fractional power gives
//! a complex number); the caller then runs the Python reference, so the result — or the exception — is exactly the
//! one the pure-Python path gives. Inputs are converted to f64 the way CPython converts an int operand (correctly
//! rounded), so int and float inputs give the same results as in Python wherever the first operation on them is a
//! float operation (true for every routed call site; the exported building blocks are twins for float inputs).

use std::hint::black_box;

use pyo3::prelude::*;
use pyo3::types::{PyDict, PyList};

// ------------------------------------------------------------------ CPython semantics used here

/// The Python code would raise or produce a non-float here: let Python run the call.
#[derive(Debug, Clone, Copy)]
pub(crate) struct Fallback;

pub(crate) type R<T> = Result<T, Fallback>;

/// `DOUBLE_IS_ODD_INTEGER` of CPython's floatobject.c.
#[inline]
fn is_odd_integer(x: f64) -> bool {
    x.abs() % 2.0 == 1.0
}

/// CPython `float_pow` (`iv ** iw` on floats). Errors (ZeroDivisionError, OverflowError) and the complex result of
/// a negative base to a fractional power are `Fallback`; so is a subnormal result, for which the C library may set
/// ERANGE (CPython would then raise OverflowError) — the Python run settles it.
#[inline]
pub(crate) fn py_pow(iv: f64, iw: f64) -> R<f64> {
    let mut iv = iv;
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
        let odd = is_odd_integer(iw);
        return Ok(if iw > 0.0 {
            if odd { iv } else { iv.abs() }
        } else if odd {
            0.0f64.copysign(iv)
        } else {
            0.0
        });
    }
    if iv == 0.0 {
        if iw < 0.0 {
            return Err(Fallback); // ZeroDivisionError: 0.0 cannot be raised to a negative power
        }
        return Ok(if is_odd_integer(iw) { iv } else { 0.0 });
    }
    let mut negate = false;
    if iv < 0.0 {
        if iw != iw.floor() {
            return Err(Fallback); // complex result
        }
        iv = -iv;
        negate = is_odd_integer(iw);
    }
    if iv == 1.0 {
        return Ok(if negate { -1.0 } else { 1.0 });
    }
    // black_box: LLVM rewrites pow(x, 0.5) as sqrt and pow(x, -1.0) as 1/x when it sees the constant; CPython calls
    // the C library's pow, and so must we.
    let ix = iv.powf(black_box(iw));
    if ix.is_infinite() || (ix != 0.0 && ix.abs() < f64::MIN_POSITIVE) {
        return Err(Fallback); // OverflowError (or a possible ERANGE underflow)
    }
    Ok(if negate { -ix } else { ix })
}

/// Python truthiness of an optional number (None and ±0.0 are false; NaN is true).
#[inline]
pub(crate) fn truthy(x: Option<f64>) -> bool {
    matches!(x, Some(v) if v != 0.0)
}

/// `max(lo, min(hi, x))` with Python's `min`/`max` (the first argument wins ties and NaN comparisons).
#[inline]
fn py_clamp(x: f64, lo: f64, hi: f64) -> f64 {
    let m = if x < hi { x } else { hi };
    if m > lo { m } else { lo }
}

macro_rules! pydict {
    ($py:expr, { $($k:literal : $v:expr),* $(,)? }) => {{
        let d = PyDict::new($py);
        $( d.set_item($k, $v)?; )*
        d
    }};
}

// ------------------------------------------------------------------ pure math (twins of dcf.py)

/// Twin of `dcf.fade(a, b, n)` for float a, b.
fn fade(a: f64, b: f64, n: i64) -> Vec<f64> {
    if n <= 1 {
        return vec![a];
    }
    (0..n).map(|i| a + (b - a) * (i as f64) / ((n - 1) as f64)).collect()
}

/// One row of `dcf.project` (field order = the dict's key order).
#[derive(Clone, Copy, Default, Debug)]
pub(crate) struct Row {
    pub revenue: f64,
    pub growth: f64,
    pub ebit: f64,
    pub margin: f64,
    pub da: f64,
    pub da_pct: f64,
    pub ebitda: f64,
    pub tax_rate: f64,
    pub taxes: f64,
    pub nopat: f64,
    pub capex: f64,
    pub capex_pct: f64,
    pub nwc: f64,
    pub nwc_pct: f64,
    pub dnwc: f64,
    pub fcff: f64,
}

/// Twin of `dcf.project(revenue0, nwc0, drv, n)`; `drv` = the fraction lists in DRIVERS order (growth, margin, da,
/// capex, nwc, tax). Rows go into `rows` (cleared first).
pub(crate) fn project_into(rows: &mut Vec<Row>, rev0: f64, nwc0: Option<f64>, drv: [&[f64]; 6], n: usize) -> R<()> {
    rows.clear();
    let mut nwc_prev = match nwc0 {
        Some(x) => x,
        None => rev0 * *drv[4].first().ok_or(Fallback)?,
    };
    if drv.iter().any(|d| d.len() < n) {
        return Err(Fallback); // IndexError
    }
    let mut rev_prev = rev0;
    for i in 0..n {
        let (g, m, da, cx, nw, t) = (drv[0][i], drv[1][i], drv[2][i], drv[3][i], drv[4][i], drv[5][i]);
        let rev = rev_prev * (1.0 + g);
        let (ebit, d, capex, nwc) = (rev * m, rev * da, rev * cx, rev * nw);
        let dnwc = nwc - nwc_prev;
        let nopat = ebit * (1.0 - t);
        rows.push(Row {
            revenue: rev,
            growth: g,
            ebit,
            margin: m,
            da: d,
            da_pct: da,
            ebitda: ebit + d,
            tax_rate: t,
            taxes: ebit * t,
            nopat,
            capex,
            capex_pct: cx,
            nwc,
            nwc_pct: nw,
            dnwc,
            fcff: nopat + d - capex - dnwc,
        });
        rev_prev = rev;
        nwc_prev = nwc;
    }
    Ok(())
}

/// Twin of `dcf.whole_years(n, frac1)` for a float frac1.
fn whole_years(n: i64, frac1: f64) -> Vec<(f64, f64, f64)> {
    (0..n.max(0)).map(|i| (if i == 0 { frac1 } else { 1.0 }, frac1 + i as f64, 1.0)).collect()
}

// Proleptic Gregorian calendar on Python ordinals (date(1, 1, 1).toordinal() == 1).
const ORD_1970: i64 = 719_163;
const ORD_MAX: i64 = 3_652_059; // date(9999, 12, 31)

fn days_from_civil(y: i64, m: i64, d: i64) -> i64 {
    let y = if m <= 2 { y - 1 } else { y };
    let era = if y >= 0 { y } else { y - 399 } / 400;
    let yoe = y - era * 400;
    let mp = (m + 9) % 12;
    let doy = (153 * mp + 2) / 5 + d - 1;
    let doe = yoe * 365 + yoe / 4 - yoe / 100 + doy;
    era * 146_097 + doe - 719_468
}

fn civil_from_days(z: i64) -> (i64, i64, i64) {
    let z = z + 719_468;
    let era = if z >= 0 { z } else { z - 146_096 } / 146_097;
    let doe = z - era * 146_097;
    let yoe = (doe - doe / 1460 + doe / 36_524 - doe / 146_096) / 365;
    let y = yoe + era * 400;
    let doy = doe - (365 * yoe + yoe / 4 - yoe / 100);
    let mp = (5 * doy + 2) / 153;
    let d = doy - (153 * mp + 2) / 5 + 1;
    let m = if mp < 10 { mp + 3 } else { mp - 9 };
    (if m <= 2 { y + 1 } else { y }, m, d)
}

fn is_leap(y: i64) -> bool {
    y % 4 == 0 && (y % 100 != 0 || y % 400 == 0)
}

/// Twin of `dcf._add_years(d, k)` on ordinals (29 Feb → 28 Feb in a common year; past 9999 Python raises).
fn add_years(ord: i64, k: i64) -> R<i64> {
    if !(1..=ORD_MAX).contains(&ord) {
        return Err(Fallback);
    }
    let (y, m, mut d) = civil_from_days(ord - ORD_1970);
    let y2 = y + k;
    if !(1..=9999).contains(&y2) {
        return Err(Fallback);
    }
    if m == 2 && d == 29 && !is_leap(y2) {
        d = 28;
    }
    Ok(days_from_civil(y2, m, d) + ORD_1970)
}

/// Twin of `dcf.date_timing(base_end, n, valdate)` on ordinals: (timing, period-end ordinals).
fn date_timing(base_end: i64, n: i64, valdate: i64) -> R<(Vec<(f64, f64, f64)>, Vec<i64>)> {
    let (mut out, mut ends, mut start, mut t) = (Vec::new(), Vec::new(), base_end, 0.0f64);
    for i in 1..=n {
        let end = add_years(base_end, i)?;
        let q = ((end - valdate) as f64) / ((end - start).max(1) as f64);
        let lo = if q > 0.0 { q } else { 0.0 }; // max(0.0, q)
        let frac = if lo < 1.0 { lo } else { 1.0 }; // min(1.0, lo)
        t += frac;
        out.push((frac, t, 1.0));
        ends.push(end);
        start = end;
    }
    Ok((out, ends))
}

/// Twin of `dcf.discount(rows, wacc, timing, mid)`: Σ PV, and (frac, t, df, pv) per row when `detail` is given.
pub(crate) fn discount(rows: &[Row], wacc: f64, timing: &[(f64, f64, f64)], mid: bool,
                       mut detail: Option<&mut Vec<(f64, f64, f64, f64)>>) -> R<f64> {
    let mut total = 0.0f64;
    for (r, &(frac, t_end, length)) in rows.iter().zip(timing) {
        let t = if mid { t_end - frac * length / 2.0 } else { t_end };
        let df = py_pow(1.0 + wacc, -t)?;
        let pv = r.fcff * frac * df;
        if let Some(d) = detail.as_deref_mut() {
            d.push((frac, t, df, pv));
        }
        total += pv;
    }
    Ok(total)
}

/// Twin of `dcf.gordon(cf_next, rate, g)`.
#[inline]
pub(crate) fn gordon(cf_next: f64, rate: f64, g: f64) -> Option<f64> {
    if rate > g { Some(cf_next / (rate - g)) } else { None }
}

/// The dict of `dcf.fcff_value` (field order = key order).
#[derive(Clone, Copy, Debug)]
pub(crate) struct Val {
    pub sum_pv: f64,
    pub tv: Option<f64>,
    pub pv_tv: Option<f64>,
    pub ev: Option<f64>,
    pub tv_pct: Option<f64>,
    pub tv_gordon: Option<f64>,
    pub tv_exit: Option<f64>,
    pub gordon_implied_exit: Option<f64>,
    pub exit_implied_g: Option<f64>,
}

/// Twin of `dcf.fcff_value(rows, wacc, g, exit_mult, timing, mid, method)`; `gordon_tv` = (method == "gordon").
pub(crate) fn fcff_value(rows: &[Row], wacc: f64, g: f64, exit_mult: Option<f64>, timing: &[(f64, f64, f64)],
                         mid: bool, gordon_tv: bool, detail: Option<&mut Vec<(f64, f64, f64, f64)>>) -> R<Val> {
    let sum_pv = discount(rows, wacc, timing, mid, detail)?;
    let last = rows.last().ok_or(Fallback)?;
    let t_n = timing.last().ok_or(Fallback)?.1;
    let half = if mid { py_pow(1.0 + wacc, 0.5)? } else { 1.0 };
    let tv_g = gordon(last.fcff * (1.0 + g), wacc, g).map(|v| v * half);
    let tv_x = exit_mult.map(|x| last.ebitda * x);
    let tv = if gordon_tv { tv_g } else { tv_x };
    let pv_tv = match tv {
        Some(v) => Some(v * py_pow(1.0 + wacc, -t_n)?),
        None => None,
    };
    let ev = pv_tv.map(|p| sum_pv + p);
    let f = last.fcff * half;
    let tv_pct = match (ev, pv_tv) {
        (Some(e), Some(p)) if e > 0.0 => Some(p / e),
        _ => None,
    };
    let gordon_implied_exit = match tv_g {
        Some(v) if last.ebitda > 0.0 => Some(v / last.ebitda),
        _ => None,
    };
    let exit_implied_g = match tv_x {
        Some(x) if x + f != 0.0 => Some((x * wacc - f) / (x + f)),
        _ => None,
    };
    Ok(Val { sum_pv, tv, pv_tv, ev, tv_pct, tv_gordon: tv_g, tv_exit: tv_x, gordon_implied_exit, exit_implied_g })
}

/// Twin of `dcf.bridge(ev, net_debt, minorities, nonop, shares, price)`: (equity, per_share, upside).
#[inline]
pub(crate) fn bridge(ev: Option<f64>, net_debt: Option<f64>, minorities: Option<f64>, nonop: Option<f64>,
                     shares: Option<f64>, price: Option<f64>) -> (Option<f64>, Option<f64>, Option<f64>) {
    let or0 = |x: Option<f64>| if truthy(x) { x.unwrap() } else { 0.0 };
    let equity = match (ev, net_debt) {
        (Some(e), Some(nd)) => Some(e - nd - or0(minorities) + or0(nonop)),
        _ => None,
    };
    let ps = match equity {
        Some(q) if truthy(shares) => Some(q / shares.unwrap()),
        _ => None,
    };
    let upside = match ps {
        Some(p) if truthy(price) => Some(p / price.unwrap() - 1.0),
        _ => None,
    };
    (equity, ps, upside)
}

/// One year of `dcf.rim` (field order = key order).
#[derive(Clone, Copy, Debug)]
struct RimRow {
    bv_begin: f64,
    roe: f64,
    ni: f64,
    payout: f64,
    div: f64,
    ri: f64,
    df: f64,
    pv_ri: f64,
    pv_div: f64,
    bv_end: f64,
}

struct RimOut {
    rows: Vec<RimRow>,
    sum_pv_ri: f64,
    tv: Option<f64>,
    pv_tv: Option<f64>,
    value: Option<f64>,
    tv_pct: Option<f64>,
    sustainable_g: f64,
}

/// Twin of `dcf.rim(bv0, roe, payout, ke, g, roe_t, payout_t)`.
fn rim(bv0: f64, roe: &[f64], payout: &[f64], ke: f64, g: f64, roe_t: Option<f64>, payout_t: Option<f64>,
       keep_rows: bool) -> R<RimOut> {
    let (mut bv, mut pv_ri) = (bv0, 0.0f64);
    let mut rows = Vec::new();
    let mut last_df = None;
    for i in 0..roe.len() {
        let p = *payout.get(i).ok_or(Fallback)?;
        let ni = roe[i] * bv;
        let div = ni * p;
        let ri = ni - ke * bv;
        let df = py_pow(1.0 + ke, -((i + 1) as f64))?;
        if keep_rows {
            rows.push(RimRow { bv_begin: bv, roe: roe[i], ni, payout: p, div, ri, df, pv_ri: ri * df, pv_div: div * df,
                               bv_end: bv + ni - div });
        }
        last_df = Some(df);
        pv_ri += ri * df;
        bv += ni - div;
    }
    let roe_t = match roe_t {
        Some(x) => x,
        None => *roe.last().ok_or(Fallback)?,
    };
    let payout_t = match payout_t {
        Some(x) => x,
        None => *payout.last().ok_or(Fallback)?,
    };
    let tv = gordon((roe_t - ke) * bv, ke, g);
    let pv_tv = match tv {
        Some(v) => Some(v * last_df.ok_or(Fallback)?),
        None => None,
    };
    let value = pv_tv.map(|p| bv0 + pv_ri + p);
    let tv_pct = match (value, pv_tv) {
        (Some(v), Some(p)) if v > 0.0 => Some(p / v),
        _ => None,
    };
    Ok(RimOut { rows, sum_pv_ri: pv_ri, tv, pv_tv, value, tv_pct, sustainable_g: roe_t * (1.0 - payout_t) })
}

/// Twin of `dcf.ddm_gordon(bv0, roe1, payout1, ke, g)`: (d1, value).
fn ddm_gordon(bv0: f64, roe1: f64, payout1: f64, ke: f64, g: f64) -> (f64, Option<f64>) {
    let d1 = bv0 * roe1 * payout1;
    (d1, gordon(d1, ke, g))
}

/// Twin of `dcf.bisect(f, lo, hi, tol, maxit)` for an f that may fall back.
pub(crate) fn bisect<F: FnMut(f64) -> R<Option<f64>>>(f: &mut F, lo: f64, hi: f64, tol: f64, maxit: usize)
                                                      -> R<Option<f64>> {
    let (mut lo, mut hi) = (lo, hi);
    let (a, b) = (f(lo)?, f(hi)?);
    let (mut flo, fhi) = match (a, b) {
        (Some(a), Some(b)) => (a, b),
        _ => return Ok(None),
    };
    if flo == 0.0 {
        return Ok(Some(lo));
    }
    if fhi == 0.0 {
        return Ok(Some(hi));
    }
    if (flo > 0.0) == (fhi > 0.0) {
        return Ok(None);
    }
    for _ in 0..maxit {
        let mid = (lo + hi) / 2.0;
        let fm = match f(mid)? {
            Some(v) => v,
            None => return Ok(None),
        };
        if fm == 0.0 || hi - lo < tol {
            return Ok(Some(mid));
        }
        if (fm > 0.0) == (flo > 0.0) {
            lo = mid;
            flo = fm;
        } else {
            hi = mid;
        }
    }
    Ok(Some((lo + hi) / 2.0))
}

/// Twin of `dcf.solve(f, lo, hi, steps)` for an f that may fall back.
pub(crate) fn solve<F: FnMut(f64) -> R<Option<f64>>>(f: &mut F, lo: f64, hi: f64, steps: usize) -> R<Option<f64>> {
    if steps == 0 {
        return Err(Fallback); // ZeroDivisionError
    }
    let (mut px, mut pv): (Option<f64>, f64) = (None, 0.0);
    for i in 0..=steps {
        let x = lo + (hi - lo) * (i as f64) / (steps as f64);
        let v = match f(x)? {
            Some(v) => v,
            None => {
                px = None;
                continue;
            }
        };
        if v == 0.0 {
            return Ok(Some(x));
        }
        if let Some(p) = px {
            if (v > 0.0) != (pv > 0.0) {
                return bisect(f, p, x, 1e-9, 200);
            }
        }
        px = Some(x);
        pv = v;
    }
    Ok(None)
}

// ------------------------------------------------------------------ the runs of _eval_fcff / _eval_rim

/// `dcf._fcff_native_ctx(ctx, n)`: (rev0, nwc0, timing, net_debt, minorities, nonop, shares, price, mid, n).
pub(crate) type CtxArgs = (f64, Option<f64>, Vec<(f64, f64, f64)>, Option<f64>, Option<f64>, Option<f64>, Option<f64>,
                           Option<f64>, bool, usize);

/// The fixed inputs of every FCFF run of one evaluation (`ctx` and `n` of `_eval_fcff`).
pub(crate) struct Fcff {
    pub rev0: f64,
    pub nwc0: Option<f64>,
    pub timing: Vec<(f64, f64, f64)>,
    pub net_debt: Option<f64>,
    pub minorities: Option<f64>,
    pub nonop: Option<f64>,
    pub shares: Option<f64>,
    pub price: Option<f64>,
    pub mid: bool,
    pub n: usize,
}

impl Fcff {
    pub(crate) fn from_args(a: CtxArgs) -> Self {
        let (rev0, nwc0, timing, net_debt, minorities, nonop, shares, price, mid, n) = a;
        Fcff { rev0, nwc0, timing, net_debt, minorities, nonop, shares, price, mid, n }
    }

    /// Per-share value of `project` → `fcff_value` → `bridge` on driver fractions (already ÷ 100), wacc and g as
    /// fractions.
    pub(crate) fn per_share(&self, drv: [&[f64]; 6], wacc: f64, g: f64, exit_mult: Option<f64>, gordon_tv: bool,
                            rows: &mut Vec<Row>) -> R<Option<f64>> {
        project_into(rows, self.rev0, self.nwc0, drv, self.n)?;
        let v = fcff_value(rows, wacc, g, exit_mult, &self.timing, self.mid, gordon_tv, None)?;
        Ok(bridge(v.ev, self.net_debt, self.minorities, self.nonop, self.shares, self.price).1)
    }

    /// `_fcff_run(ctx, n, drv_pct, w, gg, x, meth)["per_share"]` (no shift: every input + 0.0), drivers in %.
    fn run_pct(&self, frac: &[Vec<f64>; 6], w: f64, gg: f64, x: Option<f64>, gordon_tv: bool, rows: &mut Vec<Row>)
               -> R<Option<f64>> {
        let (w, gg, x) = (w + 0.0, gg + 0.0, x.map(|v| v + 0.0));
        let drv = [&frac[0][..], &frac[1][..], &frac[2][..], &frac[3][..], &frac[4][..], &frac[5][..]];
        self.per_share(drv, w / 100.0, gg / 100.0, x, gordon_tv, rows)
    }
}

/// `[v + 0.0 for v in d] → [v / 100 for v in …]` of `_fcff_run` / `_rim_run` with an empty shift.
#[inline]
fn pct_frac(v: f64) -> f64 {
    (v + 0.0) / 100.0
}

fn frac_drivers(drivers: &[Vec<f64>]) -> R<[Vec<f64>; 6]> {
    if drivers.len() != 6 {
        return Err(Fallback);
    }
    let f = |k: usize| drivers[k].iter().map(|&v| pct_frac(v)).collect::<Vec<f64>>();
    Ok([f(0), f(1), f(2), f(3), f(4), f(5)])
}

type Grid = Vec<Vec<Option<f64>>>;

fn fcff_sensitivity(c: &Fcff, drivers: &[Vec<f64>], ws: &[f64], gs: &[f64], xs: &[f64], g_main: f64,
                    x_main: Option<f64>) -> R<(Grid, Grid)> {
    let frac = frac_drivers(drivers)?;
    let mut rows = Vec::with_capacity(c.n);
    let mut wg = Vec::with_capacity(ws.len());
    for &w in ws {
        let mut line = Vec::with_capacity(gs.len());
        for &gg in gs {
            line.push(if w > gg { c.run_pct(&frac, w, gg, x_main, true, &mut rows)? } else { None });
        }
        wg.push(line);
    }
    let mut wx = Vec::with_capacity(ws.len());
    for &w in ws {
        let mut line = Vec::with_capacity(xs.len());
        for &x in xs {
            line.push(c.run_pct(&frac, w, g_main, Some(x), false, &mut rows)?);
        }
        wx.push(line);
    }
    Ok((wg, wx))
}

/// dcf._fcff_sensitivity_ref(ctx, n, d_main, ws, gs, xs, Gm, Xm) -> (wacc_g values, wacc_exit values), or None
/// (outside the twin's domain: run the reference). `drivers` = d_main's lists in DRIVERS order.
#[pyfunction]
#[allow(clippy::too_many_arguments)]
fn dcf_fcff_sensitivity(py: Python<'_>, ctx: CtxArgs, drivers: Vec<Vec<f64>>, ws: Vec<f64>, gs: Vec<f64>,
                        xs: Vec<f64>, g_main: f64, x_main: Option<f64>) -> Option<(Grid, Grid)> {
    let c = Fcff::from_args(ctx);
    py.detach(move || fcff_sensitivity(&c, &drivers, &ws, &gs, &xs, g_main, x_main).ok())
}

#[allow(clippy::too_many_arguments)]
fn fcff_solve(c: &Fcff, drivers: &[Vec<f64>], w_main: f64, g_main: f64, x_main: Option<f64>, gordon_tv: bool,
              price: f64, key: usize, lo: f64, hi: f64, steps: usize) -> R<Option<f64>> {
    let mut frac = frac_drivers(drivers)?;
    if key >= 6 {
        return Err(Fallback);
    }
    let mut rows = Vec::with_capacity(c.n);
    let mut f = |x: f64| -> R<Option<f64>> {
        let v = pct_frac(x);
        frac[key].clear();
        frac[key].resize(c.n, v);
        Ok(c.run_pct(&frac, w_main, g_main, x_main, gordon_tv, &mut rows)?.map(|ps| ps - price))
    };
    solve(&mut f, lo, hi, steps)
}

/// dcf._fcff_solve_ref(ctx, n, d_main, Wm, Gm, Xm, method, price, key, lo, hi, steps) -> (True, root or None), or
/// (False, None) outside the twin's domain. `key` = index of the driver in DRIVERS.
#[pyfunction]
#[allow(clippy::too_many_arguments)]
fn dcf_fcff_solve(py: Python<'_>, ctx: CtxArgs, drivers: Vec<Vec<f64>>, w_main: f64, g_main: f64, x_main: Option<f64>,
                  method: &str, price: f64, key: usize, lo: f64, hi: f64, steps: usize) -> (bool, Option<f64>) {
    let c = Fcff::from_args(ctx);
    let gordon_tv = method == "gordon";
    py.detach(move || match fcff_solve(&c, &drivers, w_main, g_main, x_main, gordon_tv, price, key, lo, hi, steps) {
        Ok(v) => (true, v),
        Err(Fallback) => (false, None),
    })
}

/// `_rim_run(bv0, shares, price, drv_pct, ke, gg)["per_share"]` (no shift), roe / payout in %.
fn rim_per_share(bv0: f64, shares: Option<f64>, roe_pct: &[f64], payout_frac: &[f64], ke: f64, gg: f64,
                 roe_buf: &mut Vec<f64>) -> R<Option<f64>> {
    roe_buf.clear();
    roe_buf.extend(roe_pct.iter().map(|&x| pct_frac(x)));
    let r = rim(bv0, roe_buf, payout_frac, (ke + 0.0) / 100.0, (gg + 0.0) / 100.0, None, None, false)?;
    Ok(match r.value {
        Some(v) if truthy(shares) => Some(v / shares.unwrap()),
        _ => None,
    })
}

fn payout_fracs(payout: &[f64]) -> Vec<f64> {
    payout.iter().map(|&x| py_clamp(x + 0.0, 0.0, 100.0) / 100.0).collect()
}

#[allow(clippy::too_many_arguments)]
fn rim_sensitivity(bv0: f64, shares: Option<f64>, roe: &[f64], payout: &[f64], ks: &[f64], gs: &[f64], rs: &[f64],
                   g_main: f64) -> R<(Grid, Grid)> {
    let pay = payout_fracs(payout);
    let mut buf = Vec::with_capacity(roe.len());
    let mut ke_g = Vec::with_capacity(ks.len());
    for &k in ks {
        let mut line = Vec::with_capacity(gs.len());
        for &gg in gs {
            line.push(if k > gg { rim_per_share(bv0, shares, roe, &pay, k, gg, &mut buf)? } else { None });
        }
        ke_g.push(line);
    }
    let mut ke_roe = Vec::with_capacity(ks.len());
    let mut shifted = Vec::with_capacity(roe.len());
    for &k in ks {
        let mut line = Vec::with_capacity(rs.len());
        for &r in rs {
            line.push(if k > g_main {
                shifted.clear();
                shifted.extend(roe.iter().map(|&x| x + r));
                rim_per_share(bv0, shares, &shifted, &pay, k, g_main, &mut buf)?
            } else {
                None
            });
        }
        ke_roe.push(line);
    }
    Ok((ke_g, ke_roe))
}

/// dcf._rim_sensitivity_ref(bv0, shares, price, d_main, ks, gs, rs, Gm) -> (ke_g values, ke_roe values), or None.
#[pyfunction]
#[allow(clippy::too_many_arguments)]
fn dcf_rim_sensitivity(py: Python<'_>, bv0: f64, shares: Option<f64>, roe: Vec<f64>, payout: Vec<f64>, ks: Vec<f64>,
                       gs: Vec<f64>, rs: Vec<f64>, g_main: f64) -> Option<(Grid, Grid)> {
    py.detach(move || rim_sensitivity(bv0, shares, &roe, &payout, &ks, &gs, &rs, g_main).ok())
}

/// dcf._rim_solve_ref(bv0, shares, price, d_main, Km, Gm, n, lo, hi, steps) -> (True, root or None), or
/// (False, None) outside the twin's domain.
#[pyfunction]
#[allow(clippy::too_many_arguments)]
fn dcf_rim_solve(py: Python<'_>, bv0: f64, shares: Option<f64>, price: f64, payout: Vec<f64>, k_main: f64, g_main: f64,
                 n: usize, lo: f64, hi: f64, steps: usize) -> (bool, Option<f64>) {
    py.detach(move || {
        let pay = payout_fracs(&payout);
        let (mut roe, mut buf) = (vec![0.0; n], Vec::with_capacity(n));
        let mut f = |x: f64| -> R<Option<f64>> {
            roe.iter_mut().for_each(|v| *v = x);
            Ok(rim_per_share(bv0, shares, &roe, &pay, k_main, g_main, &mut buf)?.map(|ps| ps - price))
        };
        match solve(&mut f, lo, hi, steps) {
            Ok(v) => (true, v),
            Err(Fallback) => (false, None),
        }
    })
}

// ------------------------------------------------------------------ exported building blocks (parity-tested)

/// dcf.fade(a, b, n) for float a, b.
#[pyfunction]
fn dcf_fade(a: f64, b: f64, n: i64) -> Vec<f64> {
    fade(a, b, n)
}

/// dcf.whole_years(n, frac1) for a float frac1.
#[pyfunction]
#[pyo3(signature = (n, frac1 = 1.0))]
fn dcf_whole_years(n: i64, frac1: f64) -> Vec<(f64, f64, f64)> {
    whole_years(n, frac1)
}

/// dcf.date_timing(base_end, n, valdate) on ordinals -> (timing, end ordinals), or None (Python raises).
#[pyfunction]
fn dcf_date_timing(base_end: i64, n: i64, valdate: i64) -> Option<(Vec<(f64, f64, f64)>, Vec<i64>)> {
    date_timing(base_end, n, valdate).ok()
}

fn row_dict<'py>(py: Python<'py>, r: &Row) -> PyResult<Bound<'py, PyDict>> {
    Ok(pydict!(py, {
        "revenue": r.revenue, "growth": r.growth, "ebit": r.ebit, "margin": r.margin, "da": r.da, "da_pct": r.da_pct,
        "ebitda": r.ebitda, "tax_rate": r.tax_rate, "taxes": r.taxes, "nopat": r.nopat, "capex": r.capex,
        "capex_pct": r.capex_pct, "nwc": r.nwc, "nwc_pct": r.nwc_pct, "dnwc": r.dnwc, "fcff": r.fcff,
    }))
}

/// dcf.project(revenue0, nwc0, drv, n) with drv = the six fraction lists in DRIVERS order; None where Python raises.
#[pyfunction]
fn dcf_project<'py>(py: Python<'py>, revenue0: f64, nwc0: Option<f64>, drv: Vec<Vec<f64>>, n: usize)
                    -> PyResult<Option<Bound<'py, PyList>>> {
    if drv.len() != 6 {
        return Ok(None);
    }
    let mut rows = Vec::new();
    let d = [&drv[0][..], &drv[1][..], &drv[2][..], &drv[3][..], &drv[4][..], &drv[5][..]];
    if project_into(&mut rows, revenue0, nwc0, d, n).is_err() {
        return Ok(None);
    }
    let dicts = rows.iter().map(|r| row_dict(py, r)).collect::<PyResult<Vec<_>>>()?;
    Ok(Some(PyList::new(py, dicts)?))
}

fn fcff_rows(fcff: &[f64], ebitda: &[f64]) -> Vec<Row> {
    fcff.iter().zip(ebitda).map(|(&f, &e)| Row { fcff: f, ebitda: e, ..Row::default() }).collect()
}

/// dcf.discount on rows with these fcff values -> (Σ PV, [(frac, t, df, pv)] per discounted row), or None.
#[pyfunction]
fn dcf_discount(fcff: Vec<f64>, wacc: f64, timing: Vec<(f64, f64, f64)>, mid: bool)
                -> Option<(f64, Vec<(f64, f64, f64, f64)>)> {
    let rows = fcff_rows(&fcff, &fcff);
    let mut detail = Vec::new();
    discount(&rows, wacc, &timing, mid, Some(&mut detail)).ok().map(|t| (t, detail))
}

/// dcf.gordon(cf_next, rate, g).
#[pyfunction]
fn dcf_gordon(cf_next: f64, rate: f64, g: f64) -> Option<f64> {
    gordon(cf_next, rate, g)
}

/// dcf.fcff_value(rows, wacc, g, exit_mult, timing, mid, method) on rows with these fcff / ebitda values -> the
/// same dict, or None where Python raises.
#[pyfunction]
#[pyo3(signature = (fcff, ebitda, wacc, g, exit_mult, timing, mid, method = "gordon"))]
#[allow(clippy::too_many_arguments)]
fn dcf_fcff_value<'py>(py: Python<'py>, fcff: Vec<f64>, ebitda: Vec<f64>, wacc: f64, g: f64, exit_mult: Option<f64>,
                       timing: Vec<(f64, f64, f64)>, mid: bool, method: &str) -> PyResult<Option<Bound<'py, PyDict>>> {
    if fcff.len() != ebitda.len() {
        return Ok(None);
    }
    let rows = fcff_rows(&fcff, &ebitda);
    let v = match fcff_value(&rows, wacc, g, exit_mult, &timing, mid, method == "gordon", None) {
        Ok(v) => v,
        Err(Fallback) => return Ok(None),
    };
    Ok(Some(pydict!(py, {
        "sum_pv": v.sum_pv, "tv": v.tv, "pv_tv": v.pv_tv, "ev": v.ev, "tv_pct": v.tv_pct, "tv_gordon": v.tv_gordon,
        "tv_exit": v.tv_exit, "gordon_implied_exit": v.gordon_implied_exit, "exit_implied_g": v.exit_implied_g,
    })))
}

/// dcf.bridge(ev, net_debt, minorities, nonop, shares, price).
#[pyfunction]
fn dcf_bridge<'py>(py: Python<'py>, ev: Option<f64>, net_debt: Option<f64>, minorities: Option<f64>,
                   nonop: Option<f64>, shares: Option<f64>, price: Option<f64>) -> PyResult<Bound<'py, PyDict>> {
    let (equity, ps, upside) = bridge(ev, net_debt, minorities, nonop, shares, price);
    Ok(pydict!(py, { "equity": equity, "per_share": ps, "upside": upside }))
}

/// dcf.rim(bv0, roe, payout, ke, g, roe_t, payout_t) for a float bv0 -> the same dict, or None where Python raises.
#[pyfunction]
#[pyo3(signature = (bv0, roe, payout, ke, g, roe_t = None, payout_t = None))]
#[allow(clippy::too_many_arguments)]
fn dcf_rim<'py>(py: Python<'py>, bv0: f64, roe: Vec<f64>, payout: Vec<f64>, ke: f64, g: f64, roe_t: Option<f64>,
                payout_t: Option<f64>) -> PyResult<Option<Bound<'py, PyDict>>> {
    let r = match rim(bv0, &roe, &payout, ke, g, roe_t, payout_t, true) {
        Ok(r) => r,
        Err(Fallback) => return Ok(None),
    };
    let rows = r.rows.iter().map(|x| -> PyResult<Bound<'py, PyDict>> {
        Ok(pydict!(py, {
            "bv_begin": x.bv_begin, "roe": x.roe, "ni": x.ni, "payout": x.payout, "div": x.div, "ri": x.ri,
            "df": x.df, "pv_ri": x.pv_ri, "pv_div": x.pv_div, "bv_end": x.bv_end,
        }))
    }).collect::<PyResult<Vec<_>>>()?;
    Ok(Some(pydict!(py, {
        "rows": PyList::new(py, rows)?, "bv0": bv0, "sum_pv_ri": r.sum_pv_ri, "tv": r.tv, "pv_tv": r.pv_tv,
        "value": r.value, "tv_pct": r.tv_pct, "sustainable_g": r.sustainable_g,
    })))
}

/// dcf.ddm_gordon(bv0, roe1, payout1, ke, g).
#[pyfunction]
fn dcf_ddm_gordon<'py>(py: Python<'py>, bv0: f64, roe1: f64, payout1: f64, ke: f64, g: f64)
                       -> PyResult<Bound<'py, PyDict>> {
    let (d1, value) = ddm_gordon(bv0, roe1, payout1, ke, g);
    Ok(pydict!(py, { "d1": d1, "value": value }))
}

/// Test hook: CPython `iv ** iw` on floats, or None where Python raises / returns a complex number.
#[pyfunction]
fn _dcf_pow(iv: f64, iw: f64) -> Option<f64> {
    py_pow(iv, iw).ok()
}

/// Adds this file's kernels to the extension module.
pub(crate) fn register(m: &Bound<'_, PyModule>) -> PyResult<()> {
    m.add_function(wrap_pyfunction!(dcf_fcff_sensitivity, m)?)?;
    m.add_function(wrap_pyfunction!(dcf_fcff_solve, m)?)?;
    m.add_function(wrap_pyfunction!(dcf_rim_sensitivity, m)?)?;
    m.add_function(wrap_pyfunction!(dcf_rim_solve, m)?)?;
    m.add_function(wrap_pyfunction!(dcf_fade, m)?)?;
    m.add_function(wrap_pyfunction!(dcf_whole_years, m)?)?;
    m.add_function(wrap_pyfunction!(dcf_date_timing, m)?)?;
    m.add_function(wrap_pyfunction!(dcf_project, m)?)?;
    m.add_function(wrap_pyfunction!(dcf_discount, m)?)?;
    m.add_function(wrap_pyfunction!(dcf_gordon, m)?)?;
    m.add_function(wrap_pyfunction!(dcf_fcff_value, m)?)?;
    m.add_function(wrap_pyfunction!(dcf_bridge, m)?)?;
    m.add_function(wrap_pyfunction!(dcf_rim, m)?)?;
    m.add_function(wrap_pyfunction!(dcf_ddm_gordon, m)?)?;
    m.add_function(wrap_pyfunction!(_dcf_pow, m)?)?;
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn calendar_round_trips() {
        for ord in [1i64, 719_163, 738_000, ORD_MAX] {
            let (y, m, d) = civil_from_days(ord - ORD_1970);
            assert_eq!(days_from_civil(y, m, d) + ORD_1970, ord);
        }
        // 2024-02-29 + 1 year = 2025-02-28
        let leap = days_from_civil(2024, 2, 29) + ORD_1970;
        assert_eq!(civil_from_days(add_years(leap, 1).unwrap() - ORD_1970), (2025, 2, 28));
    }

    #[test]
    fn pow_special_cases() {
        assert_eq!(py_pow(0.0, 0.0).unwrap(), 1.0);
        assert!(py_pow(0.0, -1.0).is_err());
        assert!(py_pow(-2.0, 0.5).is_err());
        assert_eq!(py_pow(-2.0, 3.0).unwrap(), -8.0);
        assert!(py_pow(10.0, 400.0).is_err());
    }
}
