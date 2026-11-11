//! Kernels of `personalbb_worker/calendar_br.py`.
//!
//! abi3 has no datetime C API, so dates cross the boundary as proleptic Gregorian ordinals (`date.toordinal()`,
//! 0001-01-01 = 1) and the Python wrapper converts back with `date.fromordinal`. The ordinal ↔ (y, m, d) helpers
//! below follow CPython's `datetime` module (`_ymd2ord` / `_ord2ymd`); the holiday table is the one in
//! `calendar_br.holidays`. All counts are integers, so "bit-identical" here means the same int / the same date.

use pyo3::exceptions::{PyOverflowError, PyValueError};
use pyo3::prelude::*;

/// `date.max.toordinal()` (9999-12-31).
pub(crate) const MAX_ORD: i64 = 3_652_059;

const DAYS_BEFORE_MONTH: [i64; 13] = [0, 0, 31, 59, 90, 120, 151, 181, 212, 243, 273, 304, 334];
const DAYS_IN_MONTH: [i64; 13] = [0, 31, 28, 31, 30, 31, 30, 31, 31, 30, 31, 30, 31];

fn is_leap(y: i64) -> bool {
    y % 4 == 0 && (y % 100 != 0 || y % 400 == 0)
}

/// CPython `_days_before_year`: days before January 1 of year y (y ≥ 1).
fn days_before_year(y: i64) -> i64 {
    let y = y - 1;
    y * 365 + y / 4 - y / 100 + y / 400
}

/// CPython `_ymd2ord` for a valid date.
pub(crate) fn ymd_to_ord(y: i64, m: i64, d: i64) -> i64 {
    days_before_year(y) + DAYS_BEFORE_MONTH[m as usize] + i64::from(m > 2 && is_leap(y)) + d
}

/// CPython `_ord2ymd` for 1 ≤ n ≤ MAX_ORD.
pub(crate) fn ord_to_ymd(n: i64) -> (i64, i64, i64) {
    const DI400Y: i64 = 146_097;
    const DI100Y: i64 = 36_524;
    const DI4Y: i64 = 1_461;
    let mut n = n - 1;
    let n400 = n.div_euclid(DI400Y);
    n = n.rem_euclid(DI400Y);
    let mut year = n400 * 400 + 1;
    let n100 = n / DI100Y;
    n %= DI100Y;
    let n4 = n / DI4Y;
    n %= DI4Y;
    let n1 = n / 365;
    n %= 365;
    year += n100 * 100 + n4 * 4 + n1;
    if n1 == 4 || n100 == 4 {
        return (year - 1, 12, 31);
    }
    let leap = n1 == 3 && (n4 != 24 || n100 == 3);
    let mut month = (n + 50) >> 5;
    let mut preceding = DAYS_BEFORE_MONTH[month as usize] + i64::from(month > 2 && leap);
    if preceding > n {
        month -= 1;
        preceding -= DAYS_IN_MONTH[month as usize] + i64::from(month == 2 && leap);
    }
    (year, month, n - preceding + 1)
}

/// `date.weekday()` from an ordinal (Monday = 0; 0001-01-01 was a Monday).
#[inline]
pub(crate) fn weekday(n: i64) -> i64 {
    (n + 6) % 7
}

/// Twin of `calendar_br.easter(year)` up to the final `date(...)`: (month, day). Python's floor `//`, `%` and
/// `divmod` are `div_euclid` / `rem_euclid` here (every divisor is positive).
pub(crate) fn easter_md(year: i64) -> (i64, i64) {
    let a = year.rem_euclid(19);
    let (b, c) = (year.div_euclid(100), year.rem_euclid(100));
    let (d, e) = (b.div_euclid(4), b.rem_euclid(4));
    let f = (b + 8).div_euclid(25);
    let g = (b - f + 1).div_euclid(3);
    let h = (19 * a + b - d - g + 15).rem_euclid(30);
    let (i, k) = (c.div_euclid(4), c.rem_euclid(4));
    let l = (32 + 2 * e + 2 * i - h - k).rem_euclid(7);
    let m = (a + 11 * h + 22 * l).div_euclid(451);
    let x = h + l - 7 * m + 114;
    (x.div_euclid(31), x.rem_euclid(31) + 1)
}

/// Twin of `calendar_br.holidays(year)` as sorted, de-duplicated ordinals (Good Friday can fall on Tiradentes).
/// Valid for 1 ≤ year ≤ 9999, the only years a `date` can carry.
pub(crate) fn holidays(year: i64) -> Vec<i64> {
    const FIXED: [(i64, i64); 8] = [(1, 1), (4, 21), (5, 1), (9, 7), (10, 12), (11, 2), (11, 15), (12, 25)];
    let mut out: Vec<i64> = FIXED.iter().map(|&(m, d)| ymd_to_ord(year, m, d)).collect();
    if year >= 2024 {
        out.push(ymd_to_ord(year, 11, 20));
    }
    let (em, ed) = easter_md(year);
    let e = ymd_to_ord(year, em, ed);
    out.extend([e - 48, e - 47, e - 2, e + 60]);
    out.sort_unstable();
    out.dedup();
    out
}

/// Holidays of the year that contains each ordinal, recomputed only when the walk crosses into a new year.
struct YearCache {
    start: i64,
    end: i64, // first ordinal of the next year
    hol: Vec<i64>,
}

impl YearCache {
    fn new(n: i64) -> Self {
        let mut c = YearCache { start: 0, end: 0, hol: Vec::new() };
        c.load(n);
        c
    }

    fn load(&mut self, n: i64) {
        let (y, _, _) = ord_to_ymd(n);
        self.start = days_before_year(y) + 1;
        self.end = days_before_year(y + 1) + 1;
        self.hol = holidays(y);
    }

    #[inline]
    fn is_business_day(&mut self, n: i64) -> bool {
        if n < self.start || n >= self.end {
            self.load(n);
        }
        weekday(n) < 5 && self.hol.binary_search(&n).is_err()
    }
}

/// Twin of `calendar_br.is_business_day` on an ordinal.
pub(crate) fn is_business_day_ord(n: i64) -> bool {
    let (y, _, _) = ord_to_ymd(n);
    weekday(n) < 5 && holidays(y).binary_search(&n).is_err()
}

/// Days of [a, b) that fall on Monday–Friday.
fn weekdays_between(a: i64, b: i64) -> i64 {
    let span = b - a;
    let mut n = span / 7 * 5;
    for d in a + span / 7 * 7..b {
        if weekday(d) < 5 {
            n += 1;
        }
    }
    n
}

/// Twin of `calendar_br.business_days(start, end)` on ordinals: business days in [start, end), 0 when end ≤ start.
/// Counted one calendar year at a time (weekdays minus the year's weekday holidays inside the range), which gives
/// the same integer as the Python day-by-day walk.
pub(crate) fn business_days_ord(start: i64, end: i64) -> i64 {
    if end <= start {
        return 0;
    }
    let mut n = 0;
    let mut a = start;
    while a < end {
        let (y, _, _) = ord_to_ymd(a);
        let b = end.min(days_before_year(y + 1) + 1);
        n += weekdays_between(a, b);
        for h in holidays(y) {
            if a <= h && h < b && weekday(h) < 5 {
                n -= 1;
            }
        }
        a = b;
    }
    n
}

/// Twin of `calendar_br.add_business_days(d, n)` on ordinals; `None` where Python's `d += timedelta(days=1)` would
/// step past `date.max` (OverflowError).
pub(crate) fn add_business_days_ord(d: i64, n: i64) -> Option<i64> {
    let mut d = d;
    let mut n = n;
    if n <= 0 {
        return Some(d);
    }
    let mut cache = YearCache::new(d);
    while n > 0 {
        if d >= MAX_ORD {
            return None;
        }
        d += 1;
        if cache.is_business_day(d) {
            n -= 1;
        }
    }
    Some(d)
}

fn check_ord(n: i64) -> PyResult<()> {
    if !(1..=MAX_ORD).contains(&n) {
        return Err(PyValueError::new_err(format!("ordinal {n} out of range")));
    }
    Ok(())
}

// ------------------------------------------------------------------ exported kernels

/// calendar_br.easter(year) without the final `date(...)`: (month, day). The wrapper builds the date, so an
/// out-of-range year raises the same ValueError as Python.
#[pyfunction]
fn calendar_br_easter(year: i64) -> (i64, i64) {
    easter_md(year)
}

/// calendar_br.holidays(year) as sorted ordinals (1 ≤ year ≤ 9999).
#[pyfunction]
fn calendar_br_holidays(year: i64) -> PyResult<Vec<i64>> {
    if !(1..=9999).contains(&year) {
        return Err(PyValueError::new_err(format!("year {year} is out of range")));
    }
    Ok(holidays(year))
}

/// calendar_br.is_business_day(date.fromordinal(n)).
#[pyfunction]
fn calendar_br_is_business_day(n: i64) -> PyResult<bool> {
    check_ord(n)?;
    Ok(is_business_day_ord(n))
}

/// calendar_br.business_days(date.fromordinal(start), date.fromordinal(end)).
#[pyfunction]
fn calendar_br_business_days(start: i64, end: i64) -> PyResult<i64> {
    check_ord(start)?;
    check_ord(end)?;
    Ok(business_days_ord(start, end))
}

/// calendar_br.add_business_days(date.fromordinal(d), n).toordinal(); OverflowError past date.max like Python.
#[pyfunction]
fn calendar_br_add_business_days(py: Python<'_>, d: i64, n: i64) -> PyResult<i64> {
    check_ord(d)?;
    py.detach(|| add_business_days_ord(d, n))
        .ok_or_else(|| PyOverflowError::new_err("date value out of range"))
}

/// Batch variant: [business_days(start, e) for e in ends], all ordinals (not routed by calendar_br itself; for
/// callers that count many spans from one start).
#[pyfunction]
fn calendar_br_business_days_many(py: Python<'_>, start: i64, ends: Vec<i64>) -> PyResult<Vec<i64>> {
    check_ord(start)?;
    for &e in &ends {
        check_ord(e)?;
    }
    Ok(py.detach(|| ends.iter().map(|&e| business_days_ord(start, e)).collect()))
}

/// Adds this file's kernels to the extension module.
pub(crate) fn register(m: &Bound<'_, PyModule>) -> PyResult<()> {
    m.add_function(wrap_pyfunction!(calendar_br_easter, m)?)?;
    m.add_function(wrap_pyfunction!(calendar_br_holidays, m)?)?;
    m.add_function(wrap_pyfunction!(calendar_br_is_business_day, m)?)?;
    m.add_function(wrap_pyfunction!(calendar_br_business_days, m)?)?;
    m.add_function(wrap_pyfunction!(calendar_br_add_business_days, m)?)?;
    m.add_function(wrap_pyfunction!(calendar_br_business_days_many, m)?)?;
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn ordinals_round_trip() {
        for n in (1..MAX_ORD).step_by(97).chain([1, 59, 60, 61, 365, 366, 730_120, MAX_ORD]) {
            let (y, m, d) = ord_to_ymd(n);
            assert_eq!(ymd_to_ord(y, m, d), n);
        }
        assert_eq!(ymd_to_ord(1, 1, 1), 1);
        assert_eq!(ord_to_ymd(MAX_ORD), (9999, 12, 31));
    }

    #[test]
    fn easter_known() {
        assert_eq!(easter_md(2024), (3, 31));
        assert_eq!(easter_md(2000), (4, 23));
    }
}
