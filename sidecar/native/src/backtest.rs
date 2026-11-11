//! Kernels of `personalbb_worker/backtest.py`.
//!
//! Same protocol as `risk.rs`: a function returns `None` when it declines its input (a value that is not an exact
//! Python float/int where Python's result or output type could differ, a non-ASCII date string, a key that is not a
//! `str`, an input on which Python raises) and the Python wrapper runs the reference implementation, which gives the
//! result or raises the exact exception. Everything else is bit-identical.
//!
//! Set iteration order: `trade()` and the turnover of `simulate()` sum over `set(a) | set(b)`, whose order depends on
//! the process's string hashes. The kernels never guess it: they build those sets with the interpreter itself
//! (`set(dict.fromkeys(keys)) | …`, the same layout as Python's `set(dict)` of a dict with those keys in that order) and
//! sum in the order Python iterates them.

use std::collections::HashMap;
use std::hint::black_box;

use pyo3::prelude::*;
use pyo3::types::{PyDict, PyFloat, PyInt, PyList, PySet, PyString};

use crate::pyfloat::{py_max, py_pow2, py_sum};

const MAX_EXACT_INT: i64 = 1 << 53;

// ------------------------------------------------------------------ conversions (decline = None)

fn fl(o: &Bound<'_, PyAny>) -> Option<f64> {
    o.cast_exact::<PyFloat>().ok().map(|x| x.value())
}

/// An exact float, or an exact int that converts to f64 exactly (|x| ≤ 2^53): Python's mixed arithmetic then
/// gives the same floats.
fn num(o: &Bound<'_, PyAny>) -> Option<f64> {
    if let Some(x) = fl(o) {
        return Some(x);
    }
    let i: i64 = o.cast_exact::<PyInt>().ok()?.extract().ok()?;
    (-MAX_EXACT_INT..=MAX_EXACT_INT).contains(&i).then_some(i as f64)
}

fn floats(o: &Bound<'_, PyAny>) -> Option<Vec<f64>> {
    let l = o.cast_exact::<PyList>().ok()?;
    let mut v = Vec::with_capacity(l.len());
    for x in l.iter() {
        v.push(fl(&x)?);
    }
    Some(v)
}

/// The items of an exact list of `str` (kept alive so `&str` can borrow from them).
fn pystrs<'py>(o: &Bound<'py, PyAny>) -> Option<Vec<Bound<'py, PyString>>> {
    let l = o.cast_exact::<PyList>().ok()?;
    let mut v = Vec::with_capacity(l.len());
    for x in l.iter() {
        v.push(x.cast_exact::<PyString>().ok()?.clone());
    }
    Some(v)
}

fn as_strs<'a>(v: &'a [Bound<'_, PyString>]) -> Option<Vec<&'a str>> {
    v.iter().map(|s| s.to_str().ok()).collect()
}

/// `bisect.bisect_left(a, x)` (CPython's loop, also for an unsorted list).
fn bisect_left(a: &[&str], x: &str) -> usize {
    let (mut lo, mut hi) = (0usize, a.len());
    while lo < hi {
        let mid = (lo + hi) / 2;
        if a[mid] < x {
            lo = mid + 1;
        } else {
            hi = mid;
        }
    }
    lo
}

// ------------------------------------------------------------------ calendar

/// `backtest.period_key(d, rebal)` as a comparable value; None (declined) for a non-ASCII date or, for "Q", a
/// month that is not two ASCII digits (Python's int() accepts more spellings: left to Python).
#[derive(PartialEq, Eq, Clone, Copy)]
enum Key<'a> {
    Prefix(&'a str),
    Quarter(&'a str, i64),
}

fn period_key<'a>(d: &'a str, rebal: &str) -> Option<Key<'a>> {
    if !d.is_ascii() {
        return None;
    }
    let pre = |n: usize| &d[..n.min(d.len())];
    match rebal {
        "M" => Some(Key::Prefix(pre(7))),
        "Q" => {
            let mm = d.get(5..7)?.as_bytes();
            if !(mm[0].is_ascii_digit() && mm[1].is_ascii_digit()) {
                return None;
            }
            let m = ((mm[0] - b'0') * 10 + (mm[1] - b'0')) as i64;
            Some(Key::Quarter(pre(4), (m - 1).div_euclid(3)))
        }
        _ => Some(Key::Prefix(pre(4))),
    }
}

/// backtest.period_key(d, rebal), or None (declined).
#[pyfunction]
fn backtest_period_key(d: &str, rebal: &str) -> Option<String> {
    Some(match period_key(d, rebal)? {
        Key::Prefix(p) => p.to_owned(),
        Key::Quarter(y, q) => format!("{y}Q{q}"),
    })
}

/// backtest.schedule(dates, i0, rebal), or None (declined).
#[pyfunction]
fn backtest_schedule(dates: &Bound<'_, PyAny>, i0: i64, rebal: &str) -> Option<Vec<i64>> {
    if i0 < 0 {
        return None; // negative indices wrap around in Python
    }
    let raw = pystrs(dates)?;
    let ds = as_strs(&raw)?;
    let mut out = vec![i0];
    let start = (i0 as usize).saturating_add(1);
    let end = ds.len().saturating_sub(1);
    if start < end {
        let mut next = period_key(ds[start], rebal)?;
        for i in start..end {
            let cur = next;
            next = period_key(ds[i + 1], rebal)?;
            if cur != next {
                out.push(i as i64);
            }
        }
    }
    Some(out)
}

/// backtest.on_calendar(dates, obs_dates, values), or None (declined). The values are returned as the same objects.
#[pyfunction]
fn backtest_on_calendar<'py>(py: Python<'py>, dates: &Bound<'py, PyAny>, obs_dates: &Bound<'py, PyAny>,
                             values: &Bound<'py, PyAny>) -> PyResult<Option<Bound<'py, PyList>>> {
    let (Some(rd), Some(ro)) = (pystrs(dates), pystrs(obs_dates)) else { return Ok(None) };
    let (Some(ds), Some(obs)) = (as_strs(&rd), as_strs(&ro)) else { return Ok(None) };
    let Ok(values) = values.cast_exact::<PyList>() else { return Ok(None) };
    let mut idx: Vec<Option<usize>> = Vec::with_capacity(ds.len());
    let mut j: isize = -1;
    for &d in &ds {
        while ((j + 1) as usize) < obs.len() && obs[(j + 1) as usize] <= d {
            j += 1;
        }
        if j >= 0 && j as usize >= values.len() {
            return Ok(None); // IndexError
        }
        idx.push((j >= 0).then_some(j as usize));
    }
    let out = PyList::empty(py);
    for k in idx {
        match k {
            Some(k) => out.append(values.get_item(k)?)?,
            None => out.append(py.None())?,
        }
    }
    Ok(Some(out))
}

// ------------------------------------------------------------------ trading

/// `set(dict.fromkeys(a)) | set(dict.fromkeys(b))` iterated by the interpreter: the order Python's
/// `set(current) | set(target)` takes for dicts with these keys in this order.
fn union_order<'py>(py: Python<'py>, a: &[Bound<'py, PyAny>], b: &[Bound<'py, PyAny>]) -> PyResult<Vec<Bound<'py, PyAny>>> {
    let set = py.get_type::<PySet>();
    let mk = |keys: &[Bound<'py, PyAny>]| -> PyResult<Bound<'py, PyAny>> {
        let d = PyDict::new(py);
        for k in keys {
            d.set_item(k, py.None())?;
        }
        set.call1((d,))
    };
    let u = mk(a)?.call_method1("__or__", (mk(b)?,))?;
    u.try_iter()?.collect()
}

/// For each element of the union, its position in `a` and in `b` (by str value).
fn positions(order: &[Bound<'_, PyAny>], a: &[&str], b: &[&str]) -> Option<Vec<(Option<usize>, Option<usize>)>> {
    let mut out = Vec::with_capacity(order.len());
    for k in order {
        let k = k.cast_exact::<PyString>().ok()?.to_str().ok()?;
        out.push((a.iter().position(|x| *x == k), b.iter().position(|x| *x == k)));
    }
    Some(out)
}

/// Twin of `backtest.trade` once the iteration order of the names is known: (post-cost value, traded).
fn trade_core(value: f64, cur: &[f64], tgt: &[f64], names: &[(Option<usize>, Option<usize>)], bps: f64) -> (f64, f64) {
    let c = bps / 1e4;
    let mut post = value;
    let mut traded = 0.0f64;
    let tol = 1e-12 * py_max(1.0, value);
    for _ in 0..50 {
        traded = py_sum(names.iter().map(|&(h, t)| {
            let tw = t.map_or(0.0, |t| tgt[t]);
            let cv = h.map_or(0.0, |h| cur[h]);
            (tw * post - cv).abs()
        }));
        let nxt = value - c * traded;
        if (nxt - post).abs() <= tol {
            post = nxt;
            break;
        }
        post = nxt;
    }
    (post, traded)
}

/// `traded` as Python returns it: the int 0 when there are no names (`sum()` of nothing).
fn traded_obj<'py>(py: Python<'py>, traded: f64, no_names: bool) -> PyResult<Bound<'py, PyAny>> {
    Ok(if no_names { 0i64.into_pyobject(py)?.into_any() } else { PyFloat::new(py, traded).into_any() })
}

/// String keys and float values of an exact dict, in order.
fn str_float_items<'py>(o: &Bound<'py, PyAny>) -> Option<(Vec<Bound<'py, PyAny>>, Vec<f64>)> {
    let d = o.cast_exact::<PyDict>().ok()?;
    let (mut ks, mut vs) = (Vec::with_capacity(d.len()), Vec::with_capacity(d.len()));
    for (k, v) in d.iter() {
        k.cast_exact::<PyString>().ok()?;
        ks.push(k);
        vs.push(fl(&v)?);
    }
    Some((ks, vs))
}

/// backtest.trade(value, current, target, bps) -> (post, traded), or None (declined).
#[pyfunction]
fn backtest_trade<'py>(py: Python<'py>, value: &Bound<'py, PyAny>, current: &Bound<'py, PyAny>,
                       target: &Bound<'py, PyAny>, bps: &Bound<'py, PyAny>) -> PyResult<Option<(f64, Bound<'py, PyAny>)>> {
    let (Some(value), Some(bps)) = (fl(value), num(bps)) else { return Ok(None) };
    let (Some((ck, cv)), Some((tk, tv))) = (str_float_items(current), str_float_items(target)) else { return Ok(None) };
    let order = union_order(py, &ck, &tk)?;
    let cs: Vec<&str> = ck.iter().map(|k| k.cast_exact::<PyString>().unwrap().to_str()).collect::<PyResult<_>>()?;
    let ts: Vec<&str> = tk.iter().map(|k| k.cast_exact::<PyString>().unwrap().to_str()).collect::<PyResult<_>>()?;
    let Some(names) = positions(&order, &cs, &ts) else { return Ok(None) };
    let (post, traded) = trade_core(value, &cv, &tv, &names, bps);
    Ok(Some((post, traded_obj(py, traded, names.is_empty())?)))
}

/// One rebalance of `simulate`, everything that does not depend on the simulated values (precomputed with the GIL).
struct Rebal {
    i: usize,
    /// target assets (column index into `cols`) and weights after the renormalisation, in tgt order
    cols: Vec<usize>,
    w: Vec<f64>,
    /// iteration order of `set(hold) | set(tgt)`: (position in hold, position in tgt)
    names: Vec<(Option<usize>, Option<usize>)>,
    /// iteration order of `set(w_old) | set(w_new)`: positions, `Some(len)` standing for "_cash"
    turn: Vec<(Option<usize>, Option<usize>)>,
}

struct Logged {
    turnover: f64,
    cost: f64,
    traded: f64,
}

/// The daily loop of `simulate` on precomputed rebalances; None = decline (a None price where Python multiplies,
/// a zero portfolio value where Python divides).
fn simulate_core(n: usize, first: usize, cols: &[Vec<Option<f64>>], rebs: &[Rebal], bps: f64, capital: f64)
                 -> Option<(Vec<f64>, Vec<Logged>)> {
    let mut units: Vec<(usize, f64)> = Vec::new();
    let mut cash = capital;
    let mut values = Vec::with_capacity(n.saturating_sub(first));
    let mut log = Vec::with_capacity(rebs.len());
    let mut next = rebs.iter().peekable();
    let mut hold = Vec::new();
    for i in first..n {
        if let Some(r) = next.next_if(|r| r.i == i) {
            hold.clear();
            for &(c, u) in &units {
                hold.push(u * cols[c][i]?);
            }
            let value = cash + py_sum(hold.iter().copied());
            let (post, traded) = trade_core(value, &hold, &r.w, &r.names, bps);
            if value == 0.0 {
                return None; // ZeroDivisionError in w_old
            }
            let (nh, nt) = (hold.len(), r.w.len());
            let w_old = |k: usize| if k == nh { cash / value } else { hold[k] / value };
            let s_new = py_sum(r.w.iter().copied());
            let w_new = |k: usize| if k == nt { 1.0 - s_new } else { r.w[k] };
            let turnover = py_sum(r.turn.iter().map(|&(o, nw)| {
                (nw.map_or(0.0, w_new) - o.map_or(0.0, w_old)).abs()
            })) / 2.0;
            units = r.cols.iter().zip(&r.w).map(|(&c, &w)| (c, w * post / cols[c][i].unwrap())).collect();
            cash = post * (1.0 - s_new);
            log.push(Logged { turnover, cost: value - post, traded });
        }
        let mut acc = Vec::with_capacity(units.len());
        for &(c, u) in &units {
            acc.push(u * cols[c][i]?);
        }
        values.push(cash + py_sum(acc));
    }
    Some((values, log))
}

/// backtest.simulate(dates, px, targets, bps, capital) -> {"dates", "values", "log"}, or None (declined).
#[pyfunction]
fn backtest_simulate<'py>(py: Python<'py>, dates: &Bound<'py, PyAny>, px: &Bound<'py, PyAny>,
                          targets: &Bound<'py, PyAny>, bps: &Bound<'py, PyAny>, capital: &Bound<'py, PyAny>)
                          -> PyResult<Option<Bound<'py, PyDict>>> {
    macro_rules! get {
        ($e:expr) => {
            match $e {
                Some(v) => v,
                None => return Ok(None),
            }
        };
    }
    let dates = get!(dates.cast_exact::<PyList>().ok());
    let px = get!(px.cast_exact::<PyDict>().ok());
    let targets = get!(targets.cast_exact::<PyDict>().ok());
    let (bps, capital) = (get!(num(bps)), get!(num(capital)));
    let n = dates.len();
    // rebalance days: int keys, visited in range order from min(targets)
    let mut days: Vec<(i64, Bound<'py, PyAny>)> = Vec::with_capacity(targets.len());
    for (k, v) in targets.iter() {
        let i: i64 = get!(k.cast_exact::<PyInt>().ok().and_then(|k| k.extract().ok()));
        days.push((i, v));
    }
    let first = get!(days.iter().map(|d| d.0).min()); // empty: ValueError in min()
    if first < 0 {
        return Ok(None);
    }
    days.retain(|d| (d.0 as usize) < n);
    days.sort_by_key(|d| d.0);
    // price columns of the assets ever targeted with w > 0
    let mut col_of: HashMap<String, usize> = HashMap::new();
    let mut cols: Vec<Vec<Option<f64>>> = Vec::new();
    let mut rebs: Vec<Rebal> = Vec::with_capacity(days.len());
    let mut tgts: Vec<Bound<'py, PyDict>> = Vec::with_capacity(days.len()); // the `tgt` dicts, logged as "weights"
    let mut hold_keys: Vec<Bound<'py, PyAny>> = Vec::new();
    let mut hold_strs: Vec<String> = Vec::new();
    let cash_key = PyString::new(py, "_cash").into_any();
    for (i, tdict) in &days {
        let i = *i as usize;
        let tdict = get!(tdict.cast_exact::<PyDict>().ok());
        let (mut keys, mut strs, mut cidx, mut ws, mut wobj) = (Vec::new(), Vec::new(), Vec::new(), Vec::new(), Vec::new());
        for (t, w) in tdict.iter() {
            let ts = get!(t.cast_exact::<PyString>().ok().and_then(|s| s.to_str().ok().map(str::to_owned)));
            let wo = w;
            let w = get!(fl(&wo));
            if !(w > 0.0) {
                continue;
            }
            if ts == "_cash" {
                return Ok(None); // would collide with the cash entry of w_old / w_new
            }
            let c = match col_of.get(&ts) {
                Some(&c) => c,
                None => {
                    let col = get!(px.get_item(&t)?); // KeyError in Python
                    let col = get!(col.cast_exact::<PyList>().ok());
                    if col.len() < n {
                        return Ok(None); // IndexError somewhere in Python
                    }
                    let mut v = Vec::with_capacity(n);
                    for x in col.iter().take(n) {
                        v.push(if x.is_none() { None } else { Some(get!(fl(&x))) });
                    }
                    cols.push(v);
                    col_of.insert(ts.clone(), cols.len() - 1);
                    cols.len() - 1
                }
            };
            if !matches!(cols[c][i], Some(p) if p != 0.0) {
                continue; // px[t][i] falsy
            }
            keys.push(t);
            strs.push(ts);
            cidx.push(c);
            ws.push(w);
            wobj.push(wo);
        }
        let s = py_sum(ws.iter().copied());
        let renorm = s > 1.0 + 1e-9;
        if renorm {
            ws = ws.iter().map(|w| w / s).collect();
        }
        let tgt = PyDict::new(py);
        for ((k, &w), orig) in keys.iter().zip(&ws).zip(&wobj) {
            if renorm {
                tgt.set_item(k, w)?;
            } else {
                tgt.set_item(k, orig)?; // the same float object Python keeps
            }
        }
        tgts.push(tgt);
        let hs: Vec<&str> = hold_strs.iter().map(String::as_str).collect();
        let ts: Vec<&str> = strs.iter().map(String::as_str).collect();
        let names = get!(positions(&union_order(py, &hold_keys, &keys)?, &hs, &ts));
        let mut ok = hold_keys.clone();
        ok.push(cash_key.clone());
        let mut nk = keys.clone();
        nk.push(cash_key.clone());
        let mut hs2 = hs.clone();
        hs2.push("_cash");
        let mut ts2 = ts.clone();
        ts2.push("_cash");
        let turn = get!(positions(&union_order(py, &ok, &nk)?, &hs2, &ts2));
        rebs.push(Rebal { i, cols: cidx, w: ws, names, turn });
        hold_keys = keys;
        hold_strs = strs;
    }
    let first = first as usize;
    let core = py.detach(|| simulate_core(n, first, &cols, &rebs, bps, capital));
    let (values, logged) = get!(core);
    let log = PyList::empty(py);
    for ((r, l), tgt) in rebs.iter().zip(&logged).zip(&tgts) {
        let row = PyDict::new(py);
        row.set_item("date", dates.get_item(r.i)?)?;
        row.set_item("index", r.i)?;
        row.set_item("n", r.cols.len())?;
        row.set_item("turnover", l.turnover)?;
        row.set_item("cost", l.cost)?;
        row.set_item("traded", traded_obj(py, l.traded, r.names.is_empty())?)?;
        row.set_item("weights", tgt)?;
        log.append(row)?;
    }
    let out = PyDict::new(py);
    out.set_item("dates", dates.get_slice(first.min(n), n))?;
    out.set_item("values", values)?;
    out.set_item("log", log)?;
    Ok(Some(out))
}

// ------------------------------------------------------------------ metrics

/// Python `base ** exp` for the CAGR (base > 0 finite, exp finite); None where CPython's float_pow takes another
/// path or raises (complex result, overflow, ERANGE underflow).
fn cagr_pow(base: f64, exp: f64) -> Option<f64> {
    if !(base > 0.0 && base.is_finite() && exp.is_finite()) {
        return None;
    }
    if base == 1.0 || exp == 0.0 {
        return Some(1.0);
    }
    let r = base.powf(black_box(exp));
    (r.is_finite() && r >= 1e-300).then_some(r)
}

fn pow2(x: f64) -> Option<f64> {
    let r = py_pow2(x);
    (!(r.is_infinite() && x.is_finite())).then_some(r)
}

struct Metrics {
    total: f64,
    cagr: Option<f64>,
    vol: Option<f64>,
    sharpe: Option<f64>,
    mdd: f64,
    dd: Vec<f64>,
}

/// Twin of `backtest._metrics` with `days` computed by the caller.
fn metrics(values: &[f64], rf_index: &[f64], days: i64) -> Option<Metrics> {
    let rets: Vec<f64> = values.windows(2).filter(|p| p[0] != 0.0).map(|p| p[1] / p[0] - 1.0).collect();
    let mut rf = Vec::with_capacity(rf_index.len().saturating_sub(1));
    for p in rf_index.windows(2) {
        if p[0] == 0.0 {
            return None; // ZeroDivisionError
        }
        rf.push(p[1] / p[0] - 1.0);
    }
    let (v0, vn) = (*values.first()?, *values.last()?);
    if v0 == 0.0 {
        return None;
    }
    let total = vn / v0 - 1.0;
    let cagr = if days >= 365 && vn > 0.0 { Some(cagr_pow(vn / v0, 365.25 / days as f64)? - 1.0) } else { None };
    let mut vol = None;
    if rets.len() > 2 {
        let m = py_sum(rets.iter().copied()) / rets.len() as f64;
        let mut sq = Vec::with_capacity(rets.len());
        for &r in &rets {
            sq.push(pow2(r - m)?);
        }
        vol = Some((py_sum(sq) / (rets.len() - 1) as f64 * 252.0).sqrt());
    }
    let ex: Vec<f64> = rets.iter().zip(&rf).map(|(r, f)| r - f).collect();
    let sharpe = match vol {
        Some(v) if !ex.is_empty() && v != 0.0 => Some(py_sum(ex.iter().copied()) / ex.len() as f64 * 252.0 / v),
        _ => None,
    };
    let (mut peak, mut mdd) = (f64::NEG_INFINITY, 0.0f64);
    let mut dd = Vec::with_capacity(values.len());
    for &v in values {
        peak = py_max(peak, v);
        if peak == 0.0 {
            return None;
        }
        let x = v / peak - 1.0;
        dd.push(x);
        if x < mdd {
            mdd = x;
        }
    }
    Some(Metrics { total, cagr, vol, sharpe, mdd, dd })
}

/// backtest._metrics(values, dates, rf_index) given days = (date(dates[-1]) − date(dates[0])).days:
/// ({total, cagr, vol, sharpe, max_drawdown, days}, drawdown), or None (declined).
#[pyfunction]
fn backtest_metrics<'py>(py: Python<'py>, values: &Bound<'py, PyAny>, rf_index: &Bound<'py, PyAny>, days: i64)
                         -> PyResult<Option<(Bound<'py, PyDict>, Vec<f64>)>> {
    let (Some(values), Some(rf)) = (floats(values), floats(rf_index)) else { return Ok(None) };
    let Some(m) = py.detach(|| metrics(&values, &rf, days)) else { return Ok(None) };
    let d = PyDict::new(py);
    d.set_item("total", m.total)?;
    d.set_item("cagr", m.cagr)?;
    d.set_item("vol", m.vol)?;
    d.set_item("sharpe", m.sharpe)?;
    d.set_item("max_drawdown", m.mdd)?;
    d.set_item("days", days)?;
    Ok(Some((d, m.dd)))
}

/// backtest.yearly(dates, series), or None (declined).
#[pyfunction]
fn backtest_yearly<'py>(py: Python<'py>, dates: &Bound<'py, PyAny>, series: &Bound<'py, PyAny>)
                        -> PyResult<Option<Bound<'py, PyList>>> {
    let Some(raw) = pystrs(dates) else { return Ok(None) };
    let Some(ds) = as_strs(&raw) else { return Ok(None) };
    if !ds.iter().all(|d| d.is_ascii()) {
        return Ok(None);
    }
    let Ok(series) = series.cast_exact::<PyDict>() else { return Ok(None) };
    let mut cols = Vec::with_capacity(series.len());
    for (name, s) in series.iter() {
        let Ok(ns) = name.cast_exact::<PyString>() else { return Ok(None) };
        if matches!(ns.to_str()?, "year" | "partial") {
            return Ok(None); // would overwrite the row's own keys
        }
        let Ok(s) = s.cast_exact::<PyList>() else { return Ok(None) };
        cols.push((name, s.clone()));
    }
    let mut ends: Vec<(&str, usize)> = Vec::new(); // year → last index, kept sorted
    for (i, d) in ds.iter().enumerate() {
        let y = &d[..4.min(d.len())];
        match ends.binary_search_by(|e| e.0.cmp(y)) {
            Ok(k) => ends[k].1 = i,
            Err(k) => ends.insert(k, (y, i)),
        }
    }
    // a value used by the row: an exact float or None, at an existing index
    let val = |s: &Bound<'py, PyList>, i: usize| -> Option<Option<f64>> {
        let x = s.get_item(i).ok()?;
        if x.is_none() { Some(None) } else { Some(Some(fl(&x)?)) }
    };
    let out = PyList::empty(py);
    let mut prev = 0usize;
    for (k, &(y, i)) in ends.iter().enumerate() {
        if y.len() != 4 || !y.bytes().all(|b| b.is_ascii_digit()) {
            return Ok(None); // int(y): other spellings left to Python
        }
        let year: i64 = y.parse().unwrap();
        let first = ds[0];
        let last = ds[ds.len() - 1];
        let partial = (k == 0 && first.get(5..).unwrap_or("") > "01-10")
            || (k == ends.len() - 1 && last.get(5..).unwrap_or("") < "12-20");
        let row = PyDict::new(py);
        row.set_item("year", year)?;
        row.set_item("partial", partial)?;
        for (name, s) in &cols {
            let Some(a) = val(s, prev) else { return Ok(None) };
            let cell = match a {
                Some(a) if a != 0.0 => {
                    let Some(Some(b)) = val(s, i) else { return Ok(None) };
                    Some(b / a - 1.0)
                }
                _ => None,
            };
            row.set_item(name, cell)?;
        }
        out.append(row)?;
        prev = i;
    }
    Ok(Some(out))
}

// ------------------------------------------------------------------ target weights

/// backtest._window(obs_dates, obs, end_excl, since), or None (declined).
#[pyfunction]
fn backtest_window<'py>(py: Python<'py>, obs_dates: &Bound<'py, PyAny>, obs: &Bound<'py, PyAny>, end_excl: &str,
                        since: &str) -> PyResult<Option<Bound<'py, PyDict>>> {
    let Some(raw) = pystrs(obs_dates) else { return Ok(None) };
    let Some(ds) = as_strs(&raw) else { return Ok(None) };
    let Ok(obs) = obs.cast_exact::<PyList>() else { return Ok(None) };
    let (a, b) = (bisect_left(&ds, since), bisect_left(&ds, end_excl));
    let out = PyDict::new(py);
    let hi = b.min(obs.len());
    for k in a..hi {
        out.set_item(&raw[k], obs.get_item(k)?)?;
    }
    Ok(Some(out))
}

/// backtest._sample_var(c), or None (declined).
#[pyfunction]
fn backtest_sample_var(c: &Bound<'_, PyAny>) -> Option<f64> {
    let c = floats(c)?;
    if c.len() < 2 {
        return None; // ZeroDivisionError
    }
    let m = py_sum(c.iter().copied()) / c.len() as f64;
    let mut sq = Vec::with_capacity(c.len());
    for &x in &c {
        sq.push(pow2(x - m)?);
    }
    Some(py_sum(sq) / (c.len() - 1) as f64)
}

/// Adds this file's kernels to the extension module.
pub(crate) fn register(m: &Bound<'_, PyModule>) -> PyResult<()> {
    m.add_function(wrap_pyfunction!(backtest_period_key, m)?)?;
    m.add_function(wrap_pyfunction!(backtest_schedule, m)?)?;
    m.add_function(wrap_pyfunction!(backtest_on_calendar, m)?)?;
    m.add_function(wrap_pyfunction!(backtest_trade, m)?)?;
    m.add_function(wrap_pyfunction!(backtest_simulate, m)?)?;
    m.add_function(wrap_pyfunction!(backtest_metrics, m)?)?;
    m.add_function(wrap_pyfunction!(backtest_yearly, m)?)?;
    m.add_function(wrap_pyfunction!(backtest_window, m)?)?;
    m.add_function(wrap_pyfunction!(backtest_sample_var, m)?)?;
    Ok(())
}
