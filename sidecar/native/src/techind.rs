//! Kernels of `personalbb_worker/techind.py`: every indicator function (sma â€¦ pivots) as a bit-identical twin of the
//! Python function of the same name, one FFI call per function (the composite studies call the Rust basics here
//! directly). The registry, study_params, run_study, the pivot period helpers and h_studies stay in Python.
//!
//! What a kernel takes; for anything else it returns None and the Python wrapper runs its own code, which stays the
//! reference (so an odd input behaves, and raises, exactly as before):
//!   * series: an exact list or tuple of exact floats, None and bools. None, a bool and a non-finite float are all "not
//!     a number" for `is_num()`, and every Python function tests its raw inputs with `is_num()` before using them, so
//!     they read alike here. An int, a float subclass (numpy.float64), a strâ€¦ returns None: ints change Python's
//!     result types (`rolling_max([1, 3], 1)` gives ints, `h - lo` of two ints is an int) and int + int is exact;
//!   * the series of one call of the same length (Python would raise IndexError or ignore a tail);
//!   * periods: exact ints in 1..=2^31 (Python divides by zero or reads odd windows for 0 and negatives);
//!   * float parameters: exact floats, or exact ints within Â±2^31 (Python's int Â· float is float(int) Â· float, and
//!     int sums of such ints are exact in f64 too);
//!   * pivots: `fib` / `first_complete` exact bools, `keys` None or a list / tuple as long as the series.
//!
//! Outputs keep Python's types: floats and None, the ints 50 / 100 of a flat RSI window and the Â±1 trend of supertrend
//! and psar. Errors: OverflowError where Python's `x ** 2` overflows (stdev and what uses it), ZeroDivisionError where
//! a Python division by zero is reachable (cci with c Â· d = 0). Evaluation order and parenthesisation follow the
//! Python line by line; Python's `max(a, b)` is `py_max`; intermediate series keep "None" apart from "not finite"
//! (`x is None` and `is_num(x)` differ on a computed inf or NaN).

use std::hint::black_box;

use pyo3::exceptions::{PyOverflowError, PyZeroDivisionError};
use pyo3::prelude::*;
use pyo3::types::{PyBool, PyDict, PyFloat, PyInt, PyList, PyTuple};

use crate::pyfloat::py_max;

type S = Vec<Option<f64>>;

/// Bound on ints taken as periods or float parameters.
const MAX_INT: i64 = 1 << 31;

// ------------------------------------------------------------------ CPython semantics used here

enum TiErr {
    ZeroDivision,
    /// `x ** 2` overflowing: CPython's OverflowError (34, 'Result too large').
    Overflow,
}

impl From<TiErr> for PyErr {
    fn from(e: TiErr) -> PyErr {
        match e {
            TiErr::ZeroDivision => PyZeroDivisionError::new_err("float division by zero"),
            TiErr::Overflow => PyOverflowError::new_err((34, "Result too large")),
        }
    }
}

type R<T> = Result<T, TiErr>;

/// Python `a / b` on floats: ZeroDivisionError when b == 0.
#[inline]
fn div(a: f64, b: f64) -> R<f64> {
    if b == 0.0 {
        return Err(TiErr::ZeroDivision);
    }
    Ok(a / b)
}

/// Python `x ** 2` on a float (CPython `float_pow`): NaN gives itself, Â±inf gives inf, 0 gives 0.0, otherwise the C
/// library's `pow(|x|, 2.0)`, OverflowError when that overflows (an underflow to a subnormal or 0 is no error).
#[inline]
fn pow2(x: f64) -> R<f64> {
    if x.is_nan() {
        return Ok(x);
    }
    if x.is_infinite() {
        return Ok(f64::INFINITY);
    }
    if x == 0.0 {
        return Ok(0.0);
    }
    let r = x.abs().powf(black_box(2.0));
    if r.is_infinite() {
        return Err(TiErr::Overflow);
    }
    Ok(r)
}

/// `is_num(x)`: the value when it is a finite number.
#[inline]
fn num(x: Option<f64>) -> Option<f64> {
    x.filter(|v| v.is_finite())
}

/// A value the Python code reads without a check because an earlier test guarantees it (e.g. a full SMA window):
/// never None there; NaN rather than a panic if that ever broke.
#[inline]
fn val(x: Option<f64>) -> f64 {
    x.unwrap_or(f64::NAN)
}

fn nones(n: usize) -> S {
    vec![None; n]
}

/// Python `a - b` of two aligned series, None where either is None (`None if a is None or b[i] is None else â€¦`).
fn diff(a: &[Option<f64>], b: &[Option<f64>]) -> S {
    a.iter()
        .zip(b)
        .map(|(&x, &y)| match (x, y) {
            (Some(x), Some(y)) => Some(x - y),
            _ => None,
        })
        .collect()
}

// ------------------------------------------------------------------ basic indicators

/// Twin of `techind.sma(v, n)`.
fn sma(v: &[Option<f64>], n: usize) -> S {
    let nf = n as f64;
    let mut total = 0.0f64;
    let mut gaps = 0i64;
    let mut out = Vec::with_capacity(v.len());
    for i in 0..v.len() {
        match num(v[i]) {
            Some(x) => total += x,
            None => gaps += 1,
        }
        if i >= n {
            match num(v[i - n]) {
                Some(o) => total -= o,
                None => gaps -= 1,
            }
        }
        out.push(if i + 1 >= n && gaps == 0 { Some(total / nf) } else { None });
    }
    out
}

/// Twin of `techind._seeded(v, n, step)`.
fn seeded<F: Fn(f64, f64) -> f64>(v: &[Option<f64>], n: usize, step: F) -> S {
    let nf = n as f64;
    let mut prev: Option<f64> = None;
    let mut seen = 0usize;
    let mut seed = 0.0f64;
    let mut out = Vec::with_capacity(v.len());
    for &x in v {
        let Some(x) = num(x) else {
            out.push(None);
            continue;
        };
        let p = match prev {
            None => {
                seed += x;
                seen += 1;
                if seen < n {
                    out.push(None);
                    continue;
                }
                seed / nf
            }
            Some(p) => step(x, p),
        };
        prev = Some(p);
        out.push(Some(p));
    }
    out
}

/// Twin of `techind.ema(v, n)`: k = 2 / (n + 1).
fn ema(v: &[Option<f64>], n: usize) -> S {
    let k = 2.0 / (n as f64 + 1.0);
    seeded(v, n, |x, prev| x * k + prev * (1.0 - k))
}

/// Twin of `techind.wilder(v, n)`.
fn wilder(v: &[Option<f64>], n: usize) -> S {
    let nf = n as f64;
    seeded(v, n, |x, prev| (prev * (nf - 1.0) + x) / nf)
}

/// Twin of `techind.stdev(v, n)`: a running `s += (v[j] - mu) ** 2` (not `sum()`), then `math.sqrt(s / n)`.
fn stdev(v: &[Option<f64>], n: usize) -> R<S> {
    let nf = n as f64;
    let m = sma(v, n);
    let mut out = Vec::with_capacity(v.len());
    for (i, mu) in m.iter().enumerate() {
        let Some(mu) = *mu else {
            out.push(None);
            continue;
        };
        let mut s = 0.0f64;
        for &x in &v[i + 1 - n..=i] {
            s += pow2(val(x) - mu)?;
        }
        out.push(Some((s / nf).sqrt()));
    }
    Ok(out)
}

/// Twin of `techind.bollinger(v, n, k)` -> (mid, upper, lower).
fn bollinger(v: &[Option<f64>], n: usize, k: f64) -> R<(S, S, S)> {
    let mid = sma(v, n);
    let sd = stdev(v, n)?;
    let band = |sgn: bool| -> S {
        mid.iter()
            .zip(&sd)
            .map(|(&m, &s)| m.map(|m| if sgn { m + k * val(s) } else { m - k * val(s) }))
            .collect()
    };
    let (upper, lower) = (band(true), band(false));
    Ok((mid, upper, lower))
}

/// An output item that Python gives as a float, an int or None.
#[derive(Clone, Copy)]
enum V {
    N,
    F(f64),
    I(i64),
}

impl V {
    /// The number as Python arithmetic sees it (an int here is small: float(int) is exact).
    fn as_opt(self) -> Option<f64> {
        match self {
            V::N => None,
            V::F(x) => Some(x),
            V::I(i) => Some(i as f64),
        }
    }
}

/// Twin of `techind.rsi(v, n)`: the int 50 / 100 of a window without loss, a float elsewhere. `max(d, 0)` keeps
/// `d` unless 0 > d (then the int 0, which the Wilder sums read as 0.0).
fn rsi(v: &[Option<f64>], n: usize) -> R<Vec<V>> {
    let mut up = Vec::with_capacity(v.len());
    let mut dn = Vec::with_capacity(v.len());
    for i in 0..v.len() {
        let pair = if i == 0 { None } else { num(v[i]).zip(num(v[i - 1])) };
        match pair {
            Some((x, p)) => {
                up.push(Some(py_max(x - p, 0.0)));
                dn.push(Some(py_max(p - x, 0.0)));
            }
            None => {
                up.push(None);
                dn.push(None);
            }
        }
    }
    let (g, l) = (wilder(&up, n), wilder(&dn, n));
    let mut out = Vec::with_capacity(v.len());
    for (&a, &b) in g.iter().zip(&l) {
        out.push(match (a, b) {
            (Some(a), Some(b)) => {
                if b == 0.0 {
                    V::I(if a == 0.0 { 50 } else { 100 })
                } else {
                    V::F(100.0 - div(100.0, 1.0 + a / b)?)
                }
            }
            _ => V::N,
        });
    }
    Ok(out)
}

/// Twin of `techind.macd(v, fast, slow, sig)` -> (macd, signal, hist).
fn macd(v: &[Option<f64>], fast: usize, slow: usize, sig: usize) -> (S, S, S) {
    let line = diff(&ema(v, fast), &ema(v, slow));
    let signal = ema(&line, sig);
    let hist = diff(&line, &signal);
    (line, signal, hist)
}

/// Twin of `techind.true_range(high, low, close)`: `max(h - lo, abs(h - pc), abs(lo - pc))`, or h - lo on a bar
/// without a previous close.
fn true_range(high: &[Option<f64>], low: &[Option<f64>], close: &[Option<f64>]) -> S {
    (0..close.len())
        .map(|i| {
            let (h, lo) = (num(high[i])?, num(low[i])?);
            let pc = if i > 0 { num(close[i - 1]) } else { None };
            Some(match pc {
                Some(pc) => py_max(py_max(h - lo, (h - pc).abs()), (lo - pc).abs()),
                None => h - lo,
            })
        })
        .collect()
}

/// Twin of `techind.atr(high, low, close, n)`.
fn atr(high: &[Option<f64>], low: &[Option<f64>], close: &[Option<f64>], n: usize) -> S {
    wilder(&true_range(high, low, close), n)
}

/// Twin of `techind.rolling_max` (highest) / `rolling_min`: the first extreme of the window (strict `>` / `<`, so
/// of 0.0 and -0.0 the earlier one), None when the window is short or holds a non-number.
fn rolling(v: &[Option<f64>], n: usize, highest: bool) -> S {
    (0..v.len())
        .map(|i| {
            if i + 1 < n {
                return None;
            }
            let mut m = if highest { f64::NEG_INFINITY } else { f64::INFINITY };
            for &x in &v[i + 1 - n..=i] {
                let x = num(x)?;
                if (highest && x > m) || (!highest && x < m) {
                    m = x;
                }
            }
            Some(m)
        })
        .collect()
}

/// `techind.shift(v, 1)`.
fn shift1(v: S) -> S {
    if v.is_empty() {
        return v;
    }
    let mut out = Vec::with_capacity(v.len());
    out.push(None);
    out.extend_from_slice(&v[..v.len() - 1]);
    out
}

/// Twin of `techind.vol_avg_prev(volume, n)`.
fn vol_avg_prev(volume: &[Option<f64>], n: usize) -> S {
    shift1(sma(volume, n))
}

/// Twin of `techind.vol_ratio(volume, n)`.
fn vol_ratio(volume: &[Option<f64>], n: usize) -> S {
    let avg = vol_avg_prev(volume, n);
    volume
        .iter()
        .zip(&avg)
        .map(|(&x, &a)| match (num(x), a) {
            (Some(x), Some(a)) if !(a <= 0.0) => Some(x / a),
            _ => None,
        })
        .collect()
}

/// Twin of `techind.vol_zscore(volume, n)`.
fn vol_zscore(volume: &[Option<f64>], n: usize) -> R<S> {
    let avg = vol_avg_prev(volume, n);
    let sd = shift1(stdev(volume, n)?);
    Ok(volume
        .iter()
        .zip(&avg)
        .zip(&sd)
        .map(|((&x, &a), &s)| match (num(x), a, s) {
            (Some(x), Some(a), Some(s)) if s != 0.0 => Some((x - a) / s),
            _ => None,
        })
        .collect())
}

// ------------------------------------------------------------------ study library

/// Twin of `techind._has_volume(volume)`.
fn has_volume(volume: Option<&[Option<f64>]>) -> bool {
    match volume {
        Some(v) => !v.is_empty() && v.iter().any(|&x| num(x).is_some_and(|x| x > 0.0)),
        None => false,
    }
}

/// Twin of `techind.typical_price(high, low, close)`.
fn typical_price(high: &[Option<f64>], low: &[Option<f64>], close: &[Option<f64>]) -> S {
    (0..close.len())
        .map(|i| {
            let c = num(close[i])?;
            let (h, lo) = (num(high[i])?, num(low[i])?);
            Some((h + lo + c) / 3.0)
        })
        .collect()
}

/// Twin of `techind.keltner(...)` -> (upper, mid, lower): `m + sgn * k * a[i]`.
fn keltner(high: &[Option<f64>], low: &[Option<f64>], close: &[Option<f64>], n: usize, atr_n: usize, k: f64)
           -> (S, S, S) {
    let mid = ema(close, n);
    let a = atr(high, low, close, atr_n);
    let band = |sgn: f64| -> S {
        mid.iter()
            .zip(&a)
            .map(|(&m, &x)| match (m, x) {
                (Some(m), Some(x)) => Some(m + sgn * k * x),
                _ => None,
            })
            .collect()
    };
    let (upper, lower) = (band(1.0), band(-1.0));
    (upper, mid, lower)
}

/// Twin of `techind.donchian(high, low, n)` -> (upper, mid, lower).
fn donchian(high: &[Option<f64>], low: &[Option<f64>], n: usize) -> (S, S, S) {
    let upper = rolling(high, n, true);
    let lower = rolling(low, n, false);
    let mid = upper
        .iter()
        .zip(&lower)
        .map(|(&u, &l)| match (u, l) {
            (Some(u), Some(l)) => Some((u + l) / 2.0),
            _ => None,
        })
        .collect();
    (upper, mid, lower)
}

type Trend = Vec<Option<i64>>;

/// Twin of `techind.supertrend(...)` -> (line, up, down, trend).
fn supertrend(high: &[Option<f64>], low: &[Option<f64>], close: &[Option<f64>], n: usize, mult: f64)
              -> (S, S, S, Trend) {
    let a = atr(high, low, close, n);
    let ln = close.len();
    let (mut line, mut up, mut down, mut trend) = (nones(ln), nones(ln), nones(ln), vec![None; ln]);
    let (mut fu, mut fl, mut pc) = (0.0f64, 0.0f64, 0.0f64);
    let mut d = 0i64;
    for i in 0..ln {
        let (Some(h), Some(lo), Some(c), Some(x)) = (num(high[i]), num(low[i]), num(close[i]), a[i]) else {
            continue;
        };
        let hl2 = (h + lo) / 2.0;
        let (bu, bl) = (hl2 + mult * x, hl2 - mult * x);
        if d == 0 {
            fu = bu;
            fl = bl;
            d = -1;
        } else {
            fu = if bu < fu || pc > fu { bu } else { fu };
            fl = if bl > fl || pc < fl { bl } else { fl };
            d = if d == -1 {
                if c > fu { 1 } else { -1 }
            } else if c < fl {
                -1
            } else {
                1
            };
        }
        pc = c;
        let v = if d == 1 { fl } else { fu };
        line[i] = Some(v);
        trend[i] = Some(d);
        if d == 1 {
            up[i] = Some(v);
        } else {
            down[i] = Some(v);
        }
    }
    (line, up, down, trend)
}

/// Twin of `techind.psar(high, low, step, max_af)` -> (sar, trend).
fn psar(high: &[Option<f64>], low: &[Option<f64>], step: f64, max_af: f64) -> (S, Trend) {
    let ln = high.len();
    let (mut sar, mut trend) = (nones(ln), vec![None; ln]);
    let st = if max_af < step { max_af } else { step }; // min(step, max_af)
    let (mut is_long, mut live) = (true, false);
    let (mut s, mut ep, mut nh, mut nl) = (0.0f64, 0.0f64, 0.0f64, 0.0f64);
    let mut af = st;
    for i in 0..ln {
        let (Some(h), Some(lo)) = (num(high[i]), num(low[i])) else {
            live = false;
            continue;
        };
        if !live {
            let prev = if i > 0 { num(high[i - 1]).zip(num(low[i - 1])) } else { None };
            let Some((ph0, pl0)) = prev else {
                continue;
            };
            let (up_move, dn_move) = (h - ph0, pl0 - lo);
            is_long = !(dn_move > 0.0 && dn_move > up_move);
            if is_long {
                ep = h;
                s = pl0;
            } else {
                ep = lo;
                s = ph0;
            }
            af = st;
            live = true;
            nh = h;
            nl = lo;
        }
        let (pl, ph) = (nl, nh);
        nl = lo;
        nh = h;
        if is_long {
            if nl <= s {
                is_long = false;
                s = ep;
                if s < ph {
                    s = ph;
                }
                if s < nh {
                    s = nh;
                }
                sar[i] = Some(s);
                af = st;
                ep = nl;
                s = s + af * (ep - s);
                if s < ph {
                    s = ph;
                }
                if s < nh {
                    s = nh;
                }
            } else {
                sar[i] = Some(s);
                if nh > ep {
                    ep = nh;
                    af += st;
                    if af > max_af {
                        af = max_af;
                    }
                }
                s = s + af * (ep - s);
                if s > pl {
                    s = pl;
                }
                if s > nl {
                    s = nl;
                }
            }
        } else if nh >= s {
            is_long = true;
            s = ep;
            if s > pl {
                s = pl;
            }
            if s > nl {
                s = nl;
            }
            sar[i] = Some(s);
            af = st;
            ep = nh;
            s = s + af * (ep - s);
            if s > pl {
                s = pl;
            }
            if s > nl {
                s = nl;
            }
        } else {
            sar[i] = Some(s);
            if nl < ep {
                ep = nl;
                af += st;
                if af > max_af {
                    af = max_af;
                }
            }
            s = s + af * (ep - s);
            if s < ph {
                s = ph;
            }
            if s < nh {
                s = nh;
            }
        }
        trend[i] = Some(if is_long { 1 } else { -1 });
    }
    (sar, trend)
}

/// Twin of `techind.cci(high, low, close, n, c)`.
fn cci(high: &[Option<f64>], low: &[Option<f64>], close: &[Option<f64>], n: usize, c: f64) -> R<S> {
    let nf = n as f64;
    let tp = typical_price(high, low, close);
    let m = sma(&tp, n);
    let mut out = Vec::with_capacity(tp.len());
    for i in 0..tp.len() {
        let (Some(mu), Some(x)) = (m[i], tp[i]) else {
            out.push(None);
            continue;
        };
        let mut d = 0.0f64;
        for &t in &tp[i + 1 - n..=i] {
            d += (val(t) - mu).abs();
        }
        d = d / nf;
        out.push(if d <= 1e-12 * py_max(1.0, mu.abs()) { None } else { Some(div(x - mu, c * d)?) });
    }
    Ok(out)
}

/// Twin of `techind.williams_r(high, low, close, n)`.
fn williams_r(high: &[Option<f64>], low: &[Option<f64>], close: &[Option<f64>], n: usize) -> R<S> {
    let (hh, ll) = (rolling(high, n, true), rolling(low, n, false));
    let mut out = Vec::with_capacity(close.len());
    for (i, &c) in close.iter().enumerate() {
        let parts = if i + 1 < n { None } else { num(c).zip(hh[i]).zip(ll[i]) };
        out.push(match parts {
            Some(((c, a), b)) if a != b => Some(div(-100.0 * (a - c), a - b)?),
            _ => None,
        });
    }
    Ok(out)
}

/// Twin of `techind.mfi(high, low, close, volume, n)`.
fn mfi(high: &[Option<f64>], low: &[Option<f64>], close: &[Option<f64>], volume: Option<&[Option<f64>]>, n: usize)
       -> R<S> {
    let Some(volume) = volume.filter(|v| has_volume(Some(*v))) else {
        return Ok(nones(close.len()));
    };
    let tp = typical_price(high, low, close);
    let flow = |positive: bool| -> S {
        (0..tp.len())
            .map(|i| {
                let p = if i > 0 { tp[i - 1] } else { None };
                let (x, p, v) = (tp[i]?, p?, num(volume[i])?);
                // `x * v if â€¦ else 0`: the int 0 only ever meets the float sums below (+ 0 = + 0.0)
                Some(if (positive && x > p) || (!positive && x < p) { x * v } else { 0.0 })
            })
            .collect()
    };
    let (pos, neg) = (flow(true), flow(false));
    let mut out = Vec::with_capacity(close.len());
    for i in 0..close.len() {
        if i < n {
            out.push(None);
            continue;
        }
        let (mut p, mut q) = (0.0f64, 0.0f64);
        let mut ok = true;
        for j in i + 1 - n..=i {
            let (Some(a), Some(b)) = (pos[j], neg[j]) else {
                ok = false;
                break;
            };
            p += a;
            q += b;
        }
        out.push(if !ok || p + q == 0.0 { None } else { Some(div(100.0 * p, p + q)?) });
    }
    Ok(out)
}

/// Twin of `techind._money_flow_volume(high, low, close, volume)`: `(0 if r == 0 else â€¦) * v`.
fn money_flow_volume(high: &[Option<f64>], low: &[Option<f64>], close: &[Option<f64>], volume: &[Option<f64>]) -> S {
    (0..close.len())
        .map(|i| {
            let c = num(close[i])?;
            let (h, lo, v) = (num(high[i])?, num(low[i])?, num(volume[i])?);
            let r = h - lo;
            Some((if r == 0.0 { 0.0 } else { ((c - lo) - (h - c)) / r }) * v)
        })
        .collect()
}

/// Twin of `techind.cmf(high, low, close, volume, n)`.
fn cmf(high: &[Option<f64>], low: &[Option<f64>], close: &[Option<f64>], volume: Option<&[Option<f64>]>, n: usize)
       -> S {
    let Some(volume) = volume.filter(|v| has_volume(Some(*v))) else {
        return nones(close.len());
    };
    let mf = money_flow_volume(high, low, close, volume);
    (0..close.len())
        .map(|i| {
            if i + 1 < n {
                return None;
            }
            let (mut f, mut vs) = (0.0f64, 0.0f64);
            for j in i + 1 - n..=i {
                let (x, v) = (mf[j]?, num(volume[j])?);
                f += x;
                vs += v;
            }
            if vs == 0.0 { None } else { Some(f / vs) }
        })
        .collect()
}

/// Twin of `techind.acc_dist(high, low, close, volume)`.
fn acc_dist(high: &[Option<f64>], low: &[Option<f64>], close: &[Option<f64>], volume: Option<&[Option<f64>]>) -> S {
    let Some(volume) = volume.filter(|v| has_volume(Some(*v))) else {
        return nones(close.len());
    };
    let mut acc = 0.0f64;
    money_flow_volume(high, low, close, volume)
        .into_iter()
        .map(|x| {
            x.map(|x| {
                acc += x;
                acc
            })
        })
        .collect()
}

/// Twin of `techind.chaikin_osc(high, low, close, volume, fast, slow)`.
fn chaikin_osc(high: &[Option<f64>], low: &[Option<f64>], close: &[Option<f64>], volume: Option<&[Option<f64>]>,
               fast: usize, slow: usize) -> S {
    let ad = acc_dist(high, low, close, volume);
    diff(&ema(&ad, fast), &ema(&ad, slow))
}

/// Twin of `techind.aroon(high, low, n)` -> (up, down, osc): `(100 * (n - (i - hi_at))) / n` is an int true division
/// of small ints, exact operands in f64, so the IEEE quotient is Python's correctly rounded one.
fn aroon(high: &[Option<f64>], low: &[Option<f64>], n: usize) -> (S, S, S) {
    let ln = high.len();
    let (mut up, mut down, mut osc) = (nones(ln), nones(ln), nones(ln));
    let ni = n as i64;
    for i in n..ln {
        let (mut hi, mut lo, mut hi_at, mut lo_at, mut ok) = (f64::NEG_INFINITY, f64::INFINITY, -1i64, -1i64, true);
        for j in i - n..=i {
            let (Some(h), Some(lw)) = (num(high[j]), num(low[j])) else {
                ok = false;
                break;
            };
            if h >= hi {
                hi = h;
                hi_at = j as i64;
            }
            if lw <= lo {
                lo = lw;
                lo_at = j as i64;
            }
        }
        if !ok {
            continue;
        }
        let ii = i as i64;
        let u = ((100 * (ni - (ii - hi_at))) as f64) / (ni as f64);
        let d = ((100 * (ni - (ii - lo_at))) as f64) / (ni as f64);
        up[i] = Some(u);
        down[i] = Some(d);
        osc[i] = Some(u - d);
    }
    (up, down, osc)
}

/// Twin of `techind.vortex(high, low, close, n)` -> (plus, minus).
fn vortex(high: &[Option<f64>], low: &[Option<f64>], close: &[Option<f64>], n: usize) -> (S, S) {
    let ln = close.len();
    let (mut vp, mut vm, mut tr) = (nones(ln), nones(ln), nones(ln));
    for i in 1..ln {
        let (Some(h), Some(lo), Some(ph), Some(pl), Some(pc)) =
            (num(high[i]), num(low[i]), num(high[i - 1]), num(low[i - 1]), num(close[i - 1]))
        else {
            continue;
        };
        vp[i] = Some((h - pl).abs());
        vm[i] = Some((lo - ph).abs());
        tr[i] = Some(py_max(py_max(h - lo, (h - pc).abs()), (lo - pc).abs()));
    }
    let (mut plus, mut minus) = (nones(ln), nones(ln));
    for i in n..ln {
        let (mut sp, mut sm, mut st) = (0.0f64, 0.0f64, 0.0f64);
        let mut ok = true;
        for j in i + 1 - n..=i {
            let (Some(a), Some(b), Some(c)) = (vp[j], vm[j], tr[j]) else {
                ok = false;
                break;
            };
            sp += a;
            sm += b;
            st += c;
        }
        if !ok || st == 0.0 {
            continue;
        }
        plus[i] = Some(sp / st);
        minus[i] = Some(sm / st);
    }
    (plus, minus)
}

/// Twin of `techind.roc(v, n)`.
fn roc(v: &[Option<f64>], n: usize) -> S {
    (0..v.len())
        .map(|i| {
            if i < n {
                return None;
            }
            let (x, p) = (num(v[i])?, num(v[i - n])?);
            if p == 0.0 { None } else { Some((100.0 * (x - p)) / p) }
        })
        .collect()
}

/// Twin of `techind.trix(close, n, sig)` -> (trix, signal).
fn trix(close: &[Option<f64>], n: usize, sig: usize) -> (S, S) {
    let e3 = ema(&ema(&ema(close, n), n), n);
    let tx: S = (0..e3.len())
        .map(|i| {
            let p = if i > 0 { e3[i - 1] } else { None };
            let (x, p) = (e3[i]?, p?);
            if p == 0.0 { None } else { Some((100.0 * (x - p)) / p) }
        })
        .collect();
    let signal = ema(&tx, sig);
    (tx, signal)
}

/// Twin of `techind.kst(close, r1, r2, r3, r4, s1, s2, s3, s4, sig)` -> (kst, signal).
fn kst(close: &[Option<f64>], r: [usize; 4], s: [usize; 4], sig: usize) -> (S, S) {
    let a = sma(&roc(close, r[0]), s[0]);
    let b = sma(&roc(close, r[1]), s[1]);
    let c = sma(&roc(close, r[2]), s[2]);
    let d = sma(&roc(close, r[3]), s[3]);
    let k: S = (0..a.len())
        .map(|i| {
            let (x, b, c, d) = (a[i]?, b[i]?, c[i]?, d[i]?);
            Some(x + 2.0 * b + 3.0 * c + 4.0 * d)
        })
        .collect();
    let signal = sma(&k, sig);
    (k, signal)
}

/// Twin of `techind.stoch_rsi(close, rsi_n, n, k, d)` -> (k, d). The RSI's ints 50 / 100 meet only comparisons and
/// float arithmetic here, where float(int) is exact: the result is all floats.
fn stoch_rsi(close: &[Option<f64>], rsi_n: usize, n: usize, k: usize, d: usize) -> R<(S, S)> {
    let r: S = rsi(close, rsi_n)?.into_iter().map(V::as_opt).collect();
    let (hh, ll) = (rolling(&r, n, true), rolling(&r, n, false));
    let raw: S = (0..r.len())
        .map(|i| {
            if i + 1 < n {
                return None;
            }
            let (x, h, l) = (r[i]?, hh[i]?, ll[i]?);
            if h == l { None } else { Some((100.0 * (x - l)) / (h - l)) }
        })
        .collect();
    let kk = if k > 1 { sma(&raw, k) } else { raw };
    let dd = sma(&kk, d);
    Ok((kk, dd))
}

/// Twin of `techind.kama(close, n, fast, slow)`: `er = 0 if vol == 0 else â€¦` (int 0 Â· float = 0.0 Â· float).
fn kama(close: &[Option<f64>], n: usize, fast: usize, slow: usize) -> S {
    let fsc = 2.0 / (fast as f64 + 1.0);
    let ssc = 2.0 / (slow as f64 + 1.0);
    let mut prev: Option<f64> = None;
    let mut out = Vec::with_capacity(close.len());
    for i in 0..close.len() {
        let ends = if i < n { None } else { num(close[i]).zip(num(close[i - n])) };
        let Some((c, p0)) = ends else {
            out.push(None);
            continue;
        };
        let mut vol = 0.0f64;
        let mut ok = true;
        for j in i + 1 - n..=i {
            let (Some(a), Some(b)) = (num(close[j]), num(close[j - 1])) else {
                ok = false;
                break;
            };
            vol += (a - b).abs();
        }
        if !ok {
            out.push(None);
            continue;
        }
        let er = if vol == 0.0 { 0.0 } else { (c - p0).abs() / vol };
        let s = er * (fsc - ssc) + ssc;
        let base = match prev {
            None => val(close[i - 1]),
            Some(p) => p,
        };
        let p = base + s * s * (c - base);
        prev = Some(p);
        out.push(Some(p));
    }
    out
}

/// Twin of `techind.ppo(v, fast, slow, sig)` -> (ppo, signal, hist).
fn ppo(v: &[Option<f64>], fast: usize, slow: usize, sig: usize) -> (S, S, S) {
    let (f, s) = (ema(v, fast), ema(v, slow));
    let line: S = f
        .iter()
        .zip(&s)
        .map(|(&a, &b)| match (a, b) {
            (Some(a), Some(b)) if b != 0.0 => Some((100.0 * (a - b)) / b),
            _ => None,
        })
        .collect();
    let signal = ema(&line, sig);
    let hist = diff(&line, &signal);
    (line, signal, hist)
}

/// Twin of `techind.pivots(...)` -> [p, r1, r2, r3, s1, s2, s3]. `brk[i]` (i > 0) = bar i opens a new period
/// (`keys[i] != keys[i - 1]`, evaluated by the caller with the GIL; None: every bar its own); `ref0` =
/// `_pivot_ref(prev)`.
fn pivots(high: &[Option<f64>], low: &[Option<f64>], close: &[Option<f64>], brk: Option<&[bool]>, fib: bool,
          ref0: Option<(f64, f64, f64)>, first_complete: bool) -> [S; 7] {
    let ln = close.len();
    let mut out: [S; 7] = std::array::from_fn(|_| nones(ln));
    let mut groups = 0u64;
    let mut ok = true;
    let (mut ch, mut cl, mut cc) = (f64::NEG_INFINITY, f64::INFINITY, 0.0f64);
    let mut rf = ref0;
    let complete0 = first_complete || rf.is_some();
    for i in 0..ln {
        if i > 0 && brk.is_none_or(|b| b[i]) {
            groups += 1;
            rf = if (groups > 1 || complete0) && ok { Some((ch, cl, cc)) } else { None };
            ok = true;
            ch = f64::NEG_INFINITY;
            cl = f64::INFINITY;
        }
        match (num(high[i]), num(low[i]), num(close[i])) {
            (Some(h), Some(lo), Some(c)) => {
                if h > ch {
                    ch = h;
                }
                if lo < cl {
                    cl = lo;
                }
                cc = c;
            }
            _ => ok = false,
        }
        let Some((hh, ll, cr)) = rf else {
            continue;
        };
        let p = (hh + ll + cr) / 3.0;
        let r = hh - ll;
        out[0][i] = Some(p);
        if fib {
            out[1][i] = Some(p + 0.382 * r);
            out[2][i] = Some(p + 0.618 * r);
            out[3][i] = Some(p + r);
            out[4][i] = Some(p - 0.382 * r);
            out[5][i] = Some(p - 0.618 * r);
            out[6][i] = Some(p - r);
        } else {
            out[1][i] = Some(2.0 * p - ll);
            out[4][i] = Some(2.0 * p - hh);
            out[2][i] = Some(p + r);
            out[5][i] = Some(p - r);
            out[3][i] = Some(hh + 2.0 * (p - ll));
            out[6][i] = Some(ll - 2.0 * (hh - p));
        }
    }
    out
}

// ------------------------------------------------------------------ Python boundary

/// A kernel's result, or None: "not for me, run the Python code".
type Out<'py> = PyResult<Option<Bound<'py, PyAny>>>;

/// `return Ok(None)` (run the Python code) when an argument is not one the kernel takes.
macro_rules! take {
    ($e:expr) => {
        match $e {
            Some(x) => x,
            None => return Ok(None),
        }
    };
}

/// A series argument (see the module docs), or None.
fn series(obj: &Bound<'_, PyAny>) -> Option<S> {
    fn item(x: &Bound<'_, PyAny>) -> Option<Option<f64>> {
        if x.is_none() {
            Some(None)
        } else if let Ok(f) = x.cast_exact::<PyFloat>() {
            Some(Some(f.value()))
        } else if x.is_exact_instance_of::<PyBool>() {
            Some(None) // is_num(True) is False
        } else {
            None
        }
    }
    if let Ok(l) = obj.cast_exact::<PyList>() {
        l.iter().map(|x| item(&x)).collect()
    } else if let Ok(t) = obj.cast_exact::<PyTuple>() {
        t.iter().map(|x| item(&x)).collect()
    } else {
        None
    }
}

/// The volume argument: Some(None) for Python None (no volume), Some(Some(series)), or None (not taken).
fn volume_arg(obj: &Bound<'_, PyAny>) -> Option<Option<S>> {
    if obj.is_none() {
        Some(None)
    } else {
        series(obj).map(Some)
    }
}

/// A period: an exact int in 1..=2^31.
fn period(obj: &Bound<'_, PyAny>) -> Option<usize> {
    if !obj.is_exact_instance_of::<PyInt>() {
        return None;
    }
    let v: i64 = obj.extract().ok()?;
    (1..=MAX_INT).contains(&v).then_some(v as usize)
}

/// A float parameter: an exact float, or an exact int within Â±2^31.
fn fparam(obj: &Bound<'_, PyAny>) -> Option<f64> {
    if let Ok(f) = obj.cast_exact::<PyFloat>() {
        return Some(f.value());
    }
    if obj.is_exact_instance_of::<PyInt>() {
        let v: i64 = obj.extract().ok()?;
        if v.abs() <= MAX_INT {
            return Some(v as f64);
        }
    }
    None
}

/// An exact bool.
fn flag(obj: &Bound<'_, PyAny>) -> Option<bool> {
    obj.cast_exact::<PyBool>().ok().map(|b| b.is_true())
}

/// All the same length.
fn aligned(series: &[&S]) -> bool {
    series.windows(2).all(|w| w[0].len() == w[1].len())
}

fn flist<'py>(py: Python<'py>, s: &[Option<f64>]) -> PyResult<Bound<'py, PyAny>> {
    Ok(PyList::new(py, s.iter().copied())?.into_any())
}

fn ilist<'py>(py: Python<'py>, s: &[Option<i64>]) -> PyResult<Bound<'py, PyAny>> {
    Ok(PyList::new(py, s.iter().copied())?.into_any())
}

fn vlist<'py>(py: Python<'py>, s: &[V]) -> PyResult<Bound<'py, PyAny>> {
    let mut items = Vec::with_capacity(s.len());
    for &x in s {
        items.push(match x {
            V::N => py.None().into_bound(py),
            V::F(f) => PyFloat::new(py, f).into_any(),
            V::I(i) => i.into_pyobject(py)?.into_any(),
        });
    }
    Ok(PyList::new(py, items)?.into_any())
}

/// A dict of float series, keys in this order (the order of the Python dict literal).
fn fdict<'py>(py: Python<'py>, items: &[(&str, &S)]) -> PyResult<Bound<'py, PyAny>> {
    let d = PyDict::new(py);
    for (k, v) in items {
        d.set_item(*k, flist(py, v)?)?;
    }
    Ok(d.into_any())
}

/// techind.sma(v, n)
#[pyfunction]
fn techind_sma<'py>(py: Python<'py>, v: &Bound<'py, PyAny>, n: &Bound<'py, PyAny>) -> Out<'py> {
    let (v, n) = (take!(series(v)), take!(period(n)));
    let out = py.detach(move || sma(&v, n));
    Ok(Some(flist(py, &out)?))
}

/// techind.ema(v, n)
#[pyfunction]
fn techind_ema<'py>(py: Python<'py>, v: &Bound<'py, PyAny>, n: &Bound<'py, PyAny>) -> Out<'py> {
    let (v, n) = (take!(series(v)), take!(period(n)));
    let out = py.detach(move || ema(&v, n));
    Ok(Some(flist(py, &out)?))
}

/// techind.wilder(v, n)
#[pyfunction]
fn techind_wilder<'py>(py: Python<'py>, v: &Bound<'py, PyAny>, n: &Bound<'py, PyAny>) -> Out<'py> {
    let (v, n) = (take!(series(v)), take!(period(n)));
    let out = py.detach(move || wilder(&v, n));
    Ok(Some(flist(py, &out)?))
}

/// techind.stdev(v, n)
#[pyfunction]
fn techind_stdev<'py>(py: Python<'py>, v: &Bound<'py, PyAny>, n: &Bound<'py, PyAny>) -> Out<'py> {
    let (v, n) = (take!(series(v)), take!(period(n)));
    let out = py.detach(move || stdev(&v, n))?;
    Ok(Some(flist(py, &out)?))
}

/// techind.bollinger(v, n, k) -> {mid, upper, lower}
#[pyfunction]
fn techind_bollinger<'py>(py: Python<'py>, v: &Bound<'py, PyAny>, n: &Bound<'py, PyAny>, k: &Bound<'py, PyAny>)
                          -> Out<'py> {
    let (v, n, k) = (take!(series(v)), take!(period(n)), take!(fparam(k)));
    let (mid, upper, lower) = py.detach(move || bollinger(&v, n, k))?;
    Ok(Some(fdict(py, &[("mid", &mid), ("upper", &upper), ("lower", &lower)])?))
}

/// techind.rsi(v, n)
#[pyfunction]
fn techind_rsi<'py>(py: Python<'py>, v: &Bound<'py, PyAny>, n: &Bound<'py, PyAny>) -> Out<'py> {
    let (v, n) = (take!(series(v)), take!(period(n)));
    let out = py.detach(move || rsi(&v, n))?;
    Ok(Some(vlist(py, &out)?))
}

/// techind.macd(v, fast, slow, sig) -> {macd, signal, hist}
#[pyfunction]
fn techind_macd<'py>(py: Python<'py>, v: &Bound<'py, PyAny>, fast: &Bound<'py, PyAny>, slow: &Bound<'py, PyAny>,
                     sig: &Bound<'py, PyAny>) -> Out<'py> {
    let v = take!(series(v));
    let (fast, slow, sig) = (take!(period(fast)), take!(period(slow)), take!(period(sig)));
    let (line, signal, hist) = py.detach(move || macd(&v, fast, slow, sig));
    Ok(Some(fdict(py, &[("macd", &line), ("signal", &signal), ("hist", &hist)])?))
}

/// The (high, low, close) arguments, aligned.
fn hlc(high: &Bound<'_, PyAny>, low: &Bound<'_, PyAny>, close: &Bound<'_, PyAny>) -> Option<(S, S, S)> {
    let (h, l, c) = (series(high)?, series(low)?, series(close)?);
    aligned(&[&h, &l, &c]).then_some((h, l, c))
}

/// techind.true_range(high, low, close)
#[pyfunction]
fn techind_true_range<'py>(py: Python<'py>, high: &Bound<'py, PyAny>, low: &Bound<'py, PyAny>,
                           close: &Bound<'py, PyAny>) -> Out<'py> {
    let (h, l, c) = take!(hlc(high, low, close));
    let out = py.detach(move || true_range(&h, &l, &c));
    Ok(Some(flist(py, &out)?))
}

/// techind.atr(high, low, close, n)
#[pyfunction]
fn techind_atr<'py>(py: Python<'py>, high: &Bound<'py, PyAny>, low: &Bound<'py, PyAny>, close: &Bound<'py, PyAny>,
                    n: &Bound<'py, PyAny>) -> Out<'py> {
    let ((h, l, c), n) = (take!(hlc(high, low, close)), take!(period(n)));
    let out = py.detach(move || atr(&h, &l, &c, n));
    Ok(Some(flist(py, &out)?))
}

/// techind.rolling_max(v, n)
#[pyfunction]
fn techind_rolling_max<'py>(py: Python<'py>, v: &Bound<'py, PyAny>, n: &Bound<'py, PyAny>) -> Out<'py> {
    let (v, n) = (take!(series(v)), take!(period(n)));
    let out = py.detach(move || rolling(&v, n, true));
    Ok(Some(flist(py, &out)?))
}

/// techind.rolling_min(v, n)
#[pyfunction]
fn techind_rolling_min<'py>(py: Python<'py>, v: &Bound<'py, PyAny>, n: &Bound<'py, PyAny>) -> Out<'py> {
    let (v, n) = (take!(series(v)), take!(period(n)));
    let out = py.detach(move || rolling(&v, n, false));
    Ok(Some(flist(py, &out)?))
}

/// techind.vol_avg_prev(volume, n)
#[pyfunction]
fn techind_vol_avg_prev<'py>(py: Python<'py>, volume: &Bound<'py, PyAny>, n: &Bound<'py, PyAny>) -> Out<'py> {
    let (v, n) = (take!(series(volume)), take!(period(n)));
    let out = py.detach(move || vol_avg_prev(&v, n));
    Ok(Some(flist(py, &out)?))
}

/// techind.vol_ratio(volume, n)
#[pyfunction]
fn techind_vol_ratio<'py>(py: Python<'py>, volume: &Bound<'py, PyAny>, n: &Bound<'py, PyAny>) -> Out<'py> {
    let (v, n) = (take!(series(volume)), take!(period(n)));
    let out = py.detach(move || vol_ratio(&v, n));
    Ok(Some(flist(py, &out)?))
}

/// techind.vol_zscore(volume, n)
#[pyfunction]
fn techind_vol_zscore<'py>(py: Python<'py>, volume: &Bound<'py, PyAny>, n: &Bound<'py, PyAny>) -> Out<'py> {
    let (v, n) = (take!(series(volume)), take!(period(n)));
    let out = py.detach(move || vol_zscore(&v, n))?;
    Ok(Some(flist(py, &out)?))
}

/// techind.typical_price(high, low, close)
#[pyfunction]
fn techind_typical_price<'py>(py: Python<'py>, high: &Bound<'py, PyAny>, low: &Bound<'py, PyAny>,
                              close: &Bound<'py, PyAny>) -> Out<'py> {
    let (h, l, c) = take!(hlc(high, low, close));
    let out = py.detach(move || typical_price(&h, &l, &c));
    Ok(Some(flist(py, &out)?))
}

/// techind.keltner(high, low, close, n, atr_n, k) -> {upper, mid, lower}
#[pyfunction]
#[allow(clippy::too_many_arguments)]
fn techind_keltner<'py>(py: Python<'py>, high: &Bound<'py, PyAny>, low: &Bound<'py, PyAny>, close: &Bound<'py, PyAny>,
                        n: &Bound<'py, PyAny>, atr_n: &Bound<'py, PyAny>, k: &Bound<'py, PyAny>) -> Out<'py> {
    let (h, l, c) = take!(hlc(high, low, close));
    let (n, atr_n, k) = (take!(period(n)), take!(period(atr_n)), take!(fparam(k)));
    let (upper, mid, lower) = py.detach(move || keltner(&h, &l, &c, n, atr_n, k));
    Ok(Some(fdict(py, &[("upper", &upper), ("mid", &mid), ("lower", &lower)])?))
}

/// techind.donchian(high, low, n) -> {upper, mid, lower}
#[pyfunction]
fn techind_donchian<'py>(py: Python<'py>, high: &Bound<'py, PyAny>, low: &Bound<'py, PyAny>, n: &Bound<'py, PyAny>)
                         -> Out<'py> {
    let (h, l, n) = (take!(series(high)), take!(series(low)), take!(period(n)));
    if !aligned(&[&h, &l]) {
        return Ok(None);
    }
    let (upper, mid, lower) = py.detach(move || donchian(&h, &l, n));
    Ok(Some(fdict(py, &[("upper", &upper), ("mid", &mid), ("lower", &lower)])?))
}

/// techind.supertrend(high, low, close, n, mult) -> {line, up, down, trend}
#[pyfunction]
fn techind_supertrend<'py>(py: Python<'py>, high: &Bound<'py, PyAny>, low: &Bound<'py, PyAny>,
                           close: &Bound<'py, PyAny>, n: &Bound<'py, PyAny>, mult: &Bound<'py, PyAny>) -> Out<'py> {
    let (h, l, c) = take!(hlc(high, low, close));
    let (n, mult) = (take!(period(n)), take!(fparam(mult)));
    let (line, up, down, trend) = py.detach(move || supertrend(&h, &l, &c, n, mult));
    let d = fdict(py, &[("line", &line), ("up", &up), ("down", &down)])?;
    d.set_item("trend", ilist(py, &trend)?)?;
    Ok(Some(d))
}

/// techind.psar(high, low, step, max_af) -> {sar, trend}
#[pyfunction]
fn techind_psar<'py>(py: Python<'py>, high: &Bound<'py, PyAny>, low: &Bound<'py, PyAny>, step: &Bound<'py, PyAny>,
                     max_af: &Bound<'py, PyAny>) -> Out<'py> {
    let (h, l) = (take!(series(high)), take!(series(low)));
    let (step, max_af) = (take!(fparam(step)), take!(fparam(max_af)));
    if !aligned(&[&h, &l]) {
        return Ok(None);
    }
    let (sar, trend) = py.detach(move || psar(&h, &l, step, max_af));
    let d = fdict(py, &[("sar", &sar)])?;
    d.set_item("trend", ilist(py, &trend)?)?;
    Ok(Some(d))
}

/// techind.cci(high, low, close, n, c)
#[pyfunction]
fn techind_cci<'py>(py: Python<'py>, high: &Bound<'py, PyAny>, low: &Bound<'py, PyAny>, close: &Bound<'py, PyAny>,
                    n: &Bound<'py, PyAny>, c: &Bound<'py, PyAny>) -> Out<'py> {
    let (h, l, cl) = take!(hlc(high, low, close));
    let (n, c) = (take!(period(n)), take!(fparam(c)));
    let out = py.detach(move || cci(&h, &l, &cl, n, c))?;
    Ok(Some(flist(py, &out)?))
}

/// techind.williams_r(high, low, close, n)
#[pyfunction]
fn techind_williams_r<'py>(py: Python<'py>, high: &Bound<'py, PyAny>, low: &Bound<'py, PyAny>,
                           close: &Bound<'py, PyAny>, n: &Bound<'py, PyAny>) -> Out<'py> {
    let ((h, l, c), n) = (take!(hlc(high, low, close)), take!(period(n)));
    let out = py.detach(move || williams_r(&h, &l, &c, n))?;
    Ok(Some(flist(py, &out)?))
}

/// The (high, low, close, volume) arguments, aligned. A Python None volume, or one without any positive number
/// (`_has_volume` False: Python returns Nones without indexing it, whatever its length), is no volume.
type Hlcv = (S, S, S, Option<S>);

fn hlcv(high: &Bound<'_, PyAny>, low: &Bound<'_, PyAny>, close: &Bound<'_, PyAny>, volume: &Bound<'_, PyAny>)
        -> Option<Hlcv> {
    let (h, l, c) = hlc(high, low, close)?;
    let v = volume_arg(volume)?.filter(|v| has_volume(Some(v)));
    if v.as_ref().is_some_and(|v| v.len() != c.len()) {
        return None;
    }
    Some((h, l, c, v))
}

/// techind.mfi(high, low, close, volume, n)
#[pyfunction]
fn techind_mfi<'py>(py: Python<'py>, high: &Bound<'py, PyAny>, low: &Bound<'py, PyAny>, close: &Bound<'py, PyAny>,
                    volume: &Bound<'py, PyAny>, n: &Bound<'py, PyAny>) -> Out<'py> {
    let ((h, l, c, v), n) = (take!(hlcv(high, low, close, volume)), take!(period(n)));
    let out = py.detach(move || mfi(&h, &l, &c, v.as_deref(), n))?;
    Ok(Some(flist(py, &out)?))
}

/// techind.cmf(high, low, close, volume, n)
#[pyfunction]
fn techind_cmf<'py>(py: Python<'py>, high: &Bound<'py, PyAny>, low: &Bound<'py, PyAny>, close: &Bound<'py, PyAny>,
                    volume: &Bound<'py, PyAny>, n: &Bound<'py, PyAny>) -> Out<'py> {
    let ((h, l, c, v), n) = (take!(hlcv(high, low, close, volume)), take!(period(n)));
    let out = py.detach(move || cmf(&h, &l, &c, v.as_deref(), n));
    Ok(Some(flist(py, &out)?))
}

/// techind.acc_dist(high, low, close, volume)
#[pyfunction]
fn techind_acc_dist<'py>(py: Python<'py>, high: &Bound<'py, PyAny>, low: &Bound<'py, PyAny>,
                         close: &Bound<'py, PyAny>, volume: &Bound<'py, PyAny>) -> Out<'py> {
    let (h, l, c, v) = take!(hlcv(high, low, close, volume));
    let out = py.detach(move || acc_dist(&h, &l, &c, v.as_deref()));
    Ok(Some(flist(py, &out)?))
}

/// techind.chaikin_osc(high, low, close, volume, fast, slow)
#[pyfunction]
#[allow(clippy::too_many_arguments)]
fn techind_chaikin_osc<'py>(py: Python<'py>, high: &Bound<'py, PyAny>, low: &Bound<'py, PyAny>,
                            close: &Bound<'py, PyAny>, volume: &Bound<'py, PyAny>, fast: &Bound<'py, PyAny>,
                            slow: &Bound<'py, PyAny>) -> Out<'py> {
    let (h, l, c, v) = take!(hlcv(high, low, close, volume));
    let (fast, slow) = (take!(period(fast)), take!(period(slow)));
    let out = py.detach(move || chaikin_osc(&h, &l, &c, v.as_deref(), fast, slow));
    Ok(Some(flist(py, &out)?))
}

/// techind.aroon(high, low, n) -> {up, down, osc}
#[pyfunction]
fn techind_aroon<'py>(py: Python<'py>, high: &Bound<'py, PyAny>, low: &Bound<'py, PyAny>, n: &Bound<'py, PyAny>)
                      -> Out<'py> {
    let (h, l, n) = (take!(series(high)), take!(series(low)), take!(period(n)));
    if !aligned(&[&h, &l]) {
        return Ok(None);
    }
    let (up, down, osc) = py.detach(move || aroon(&h, &l, n));
    Ok(Some(fdict(py, &[("up", &up), ("down", &down), ("osc", &osc)])?))
}

/// techind.vortex(high, low, close, n) -> {plus, minus}
#[pyfunction]
fn techind_vortex<'py>(py: Python<'py>, high: &Bound<'py, PyAny>, low: &Bound<'py, PyAny>, close: &Bound<'py, PyAny>,
                       n: &Bound<'py, PyAny>) -> Out<'py> {
    let ((h, l, c), n) = (take!(hlc(high, low, close)), take!(period(n)));
    let (plus, minus) = py.detach(move || vortex(&h, &l, &c, n));
    Ok(Some(fdict(py, &[("plus", &plus), ("minus", &minus)])?))
}

/// techind.roc(v, n)
#[pyfunction]
fn techind_roc<'py>(py: Python<'py>, v: &Bound<'py, PyAny>, n: &Bound<'py, PyAny>) -> Out<'py> {
    let (v, n) = (take!(series(v)), take!(period(n)));
    let out = py.detach(move || roc(&v, n));
    Ok(Some(flist(py, &out)?))
}

/// techind.trix(close, n, sig) -> {trix, signal}
#[pyfunction]
fn techind_trix<'py>(py: Python<'py>, close: &Bound<'py, PyAny>, n: &Bound<'py, PyAny>, sig: &Bound<'py, PyAny>)
                     -> Out<'py> {
    let (c, n, sig) = (take!(series(close)), take!(period(n)), take!(period(sig)));
    let (tx, signal) = py.detach(move || trix(&c, n, sig));
    Ok(Some(fdict(py, &[("trix", &tx), ("signal", &signal)])?))
}

/// techind.kst(close, r1, r2, r3, r4, s1, s2, s3, s4, sig) -> {kst, signal}
#[pyfunction]
#[allow(clippy::too_many_arguments)]
fn techind_kst<'py>(py: Python<'py>, close: &Bound<'py, PyAny>, r1: &Bound<'py, PyAny>, r2: &Bound<'py, PyAny>,
                    r3: &Bound<'py, PyAny>, r4: &Bound<'py, PyAny>, s1: &Bound<'py, PyAny>, s2: &Bound<'py, PyAny>,
                    s3: &Bound<'py, PyAny>, s4: &Bound<'py, PyAny>, sig: &Bound<'py, PyAny>) -> Out<'py> {
    let c = take!(series(close));
    let r = [take!(period(r1)), take!(period(r2)), take!(period(r3)), take!(period(r4))];
    let s = [take!(period(s1)), take!(period(s2)), take!(period(s3)), take!(period(s4))];
    let sig = take!(period(sig));
    let (k, signal) = py.detach(move || kst(&c, r, s, sig));
    Ok(Some(fdict(py, &[("kst", &k), ("signal", &signal)])?))
}

/// techind.stoch_rsi(close, rsi_n, n, k, d) -> {k, d}
#[pyfunction]
fn techind_stoch_rsi<'py>(py: Python<'py>, close: &Bound<'py, PyAny>, rsi_n: &Bound<'py, PyAny>,
                          n: &Bound<'py, PyAny>, k: &Bound<'py, PyAny>, d: &Bound<'py, PyAny>) -> Out<'py> {
    let c = take!(series(close));
    let (rsi_n, n, k, d) = (take!(period(rsi_n)), take!(period(n)), take!(period(k)), take!(period(d)));
    let (kk, dd) = py.detach(move || stoch_rsi(&c, rsi_n, n, k, d))?;
    Ok(Some(fdict(py, &[("k", &kk), ("d", &dd)])?))
}

/// techind.kama(close, n, fast, slow)
#[pyfunction]
fn techind_kama<'py>(py: Python<'py>, close: &Bound<'py, PyAny>, n: &Bound<'py, PyAny>, fast: &Bound<'py, PyAny>,
                     slow: &Bound<'py, PyAny>) -> Out<'py> {
    let c = take!(series(close));
    let (n, fast, slow) = (take!(period(n)), take!(period(fast)), take!(period(slow)));
    let out = py.detach(move || kama(&c, n, fast, slow));
    Ok(Some(flist(py, &out)?))
}

/// techind.ppo(v, fast, slow, sig) -> {ppo, signal, hist}
#[pyfunction]
fn techind_ppo<'py>(py: Python<'py>, v: &Bound<'py, PyAny>, fast: &Bound<'py, PyAny>, slow: &Bound<'py, PyAny>,
                    sig: &Bound<'py, PyAny>) -> Out<'py> {
    let v = take!(series(v));
    let (fast, slow, sig) = (take!(period(fast)), take!(period(slow)), take!(period(sig)));
    let (line, signal, hist) = py.detach(move || ppo(&v, fast, slow, sig));
    Ok(Some(fdict(py, &[("ppo", &line), ("signal", &signal), ("hist", &hist)])?))
}

/// The period breaks of `keys` (Python's `keys[i] != keys[i - 1]`, rich comparison), or None when it is not a list
/// or tuple of the series' length.
fn period_breaks(keys: &Bound<'_, PyAny>, ln: usize) -> PyResult<Option<Vec<bool>>> {
    let items: Vec<Bound<'_, PyAny>> = if let Ok(l) = keys.cast_exact::<PyList>() {
        l.iter().collect()
    } else if let Ok(t) = keys.cast_exact::<PyTuple>() {
        t.iter().collect()
    } else {
        return Ok(None);
    };
    if items.len() != ln {
        return Ok(None);
    }
    let mut brk = vec![false; ln];
    for i in 1..ln {
        brk[i] = items[i].ne(&items[i - 1])?;
    }
    Ok(Some(brk))
}

/// techind.pivots(high, low, close, keys, fib, prev, first_complete) with `ref_` = `_pivot_ref(prev)` (None or the
/// (high, low, close) tuple) -> {p, r1, r2, r3, s1, s2, s3}
#[pyfunction]
#[allow(clippy::too_many_arguments)]
fn techind_pivots<'py>(py: Python<'py>, high: &Bound<'py, PyAny>, low: &Bound<'py, PyAny>, close: &Bound<'py, PyAny>,
                       keys: &Bound<'py, PyAny>, fib: &Bound<'py, PyAny>, ref_: &Bound<'py, PyAny>,
                       first_complete: &Bound<'py, PyAny>) -> Out<'py> {
    let (h, l, c) = take!(hlc(high, low, close));
    let (fib, fc) = (take!(flag(fib)), take!(flag(first_complete)));
    let ref0 = if ref_.is_none() {
        None
    } else {
        let t = take!(ref_.cast_exact::<PyTuple>().ok());
        if t.len() != 3 {
            return Ok(None);
        }
        Some((take!(fparam(&t.get_item(0)?)), take!(fparam(&t.get_item(1)?)), take!(fparam(&t.get_item(2)?))))
    };
    let brk = if keys.is_none() { None } else { Some(take!(period_breaks(keys, c.len())?)) };
    let out = py.detach(move || pivots(&h, &l, &c, brk.as_deref(), fib, ref0, fc));
    let names = ["p", "r1", "r2", "r3", "s1", "s2", "s3"];
    let items: Vec<(&str, &S)> = names.iter().copied().zip(out.iter()).collect();
    Ok(Some(fdict(py, &items)?))
}

/// Adds this file's kernels to the extension module.
pub(crate) fn register(m: &Bound<'_, PyModule>) -> PyResult<()> {
    m.add_function(wrap_pyfunction!(techind_sma, m)?)?;
    m.add_function(wrap_pyfunction!(techind_ema, m)?)?;
    m.add_function(wrap_pyfunction!(techind_wilder, m)?)?;
    m.add_function(wrap_pyfunction!(techind_stdev, m)?)?;
    m.add_function(wrap_pyfunction!(techind_bollinger, m)?)?;
    m.add_function(wrap_pyfunction!(techind_rsi, m)?)?;
    m.add_function(wrap_pyfunction!(techind_macd, m)?)?;
    m.add_function(wrap_pyfunction!(techind_true_range, m)?)?;
    m.add_function(wrap_pyfunction!(techind_atr, m)?)?;
    m.add_function(wrap_pyfunction!(techind_rolling_max, m)?)?;
    m.add_function(wrap_pyfunction!(techind_rolling_min, m)?)?;
    m.add_function(wrap_pyfunction!(techind_vol_avg_prev, m)?)?;
    m.add_function(wrap_pyfunction!(techind_vol_ratio, m)?)?;
    m.add_function(wrap_pyfunction!(techind_vol_zscore, m)?)?;
    m.add_function(wrap_pyfunction!(techind_typical_price, m)?)?;
    m.add_function(wrap_pyfunction!(techind_keltner, m)?)?;
    m.add_function(wrap_pyfunction!(techind_donchian, m)?)?;
    m.add_function(wrap_pyfunction!(techind_supertrend, m)?)?;
    m.add_function(wrap_pyfunction!(techind_psar, m)?)?;
    m.add_function(wrap_pyfunction!(techind_cci, m)?)?;
    m.add_function(wrap_pyfunction!(techind_williams_r, m)?)?;
    m.add_function(wrap_pyfunction!(techind_mfi, m)?)?;
    m.add_function(wrap_pyfunction!(techind_cmf, m)?)?;
    m.add_function(wrap_pyfunction!(techind_acc_dist, m)?)?;
    m.add_function(wrap_pyfunction!(techind_chaikin_osc, m)?)?;
    m.add_function(wrap_pyfunction!(techind_aroon, m)?)?;
    m.add_function(wrap_pyfunction!(techind_vortex, m)?)?;
    m.add_function(wrap_pyfunction!(techind_roc, m)?)?;
    m.add_function(wrap_pyfunction!(techind_trix, m)?)?;
    m.add_function(wrap_pyfunction!(techind_kst, m)?)?;
    m.add_function(wrap_pyfunction!(techind_stoch_rsi, m)?)?;
    m.add_function(wrap_pyfunction!(techind_kama, m)?)?;
    m.add_function(wrap_pyfunction!(techind_ppo, m)?)?;
    m.add_function(wrap_pyfunction!(techind_pivots, m)?)?;
    Ok(())
}
