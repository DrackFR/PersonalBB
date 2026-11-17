//! Twin of CPython's `random.Random(seed)` for an int seed: MT19937 seeded with `init_by_array` over the 32-bit words
//! of |seed|, `random()` (53 bits), `gauss()` (with its cached second value) and `randrange(n)` (rejection over
//! `getrandbits(n.bit_length())`). Same stream as Python draw for draw, so a kernel that replaces a Python loop using
//! `random.Random(seed)` gives the same numbers.
#![allow(dead_code)]

use pyo3::exceptions::PyValueError;
use pyo3::prelude::*;

const N: usize = 624;
const M: usize = 397;

#[derive(Clone)]
pub(crate) struct PyRandom {
    mt: [u32; N],
    idx: usize,
    gauss_next: Option<f64>,
}

impl PyRandom {
    /// `random.Random(seed)` for an int seed (the sign is dropped, as CPython does).
    pub(crate) fn new(seed: i128) -> Self {
        let mut a = seed.unsigned_abs();
        let mut key = Vec::new();
        loop {
            key.push(a as u32);
            a >>= 32;
            if a == 0 {
                break;
            }
        }
        let mut r = PyRandom { mt: [0; N], idx: N, gauss_next: None };
        r.init_genrand(19650218);
        let (mut i, mut j) = (1usize, 0usize);
        for _ in 0..N.max(key.len()) {
            r.mt[i] = (r.mt[i] ^ (r.mt[i - 1] ^ (r.mt[i - 1] >> 30)).wrapping_mul(1664525))
                .wrapping_add(key[j])
                .wrapping_add(j as u32);
            i += 1;
            j += 1;
            if i >= N {
                r.mt[0] = r.mt[N - 1];
                i = 1;
            }
            if j >= key.len() {
                j = 0;
            }
        }
        for _ in 0..N - 1 {
            r.mt[i] = (r.mt[i] ^ (r.mt[i - 1] ^ (r.mt[i - 1] >> 30)).wrapping_mul(1566083941)).wrapping_sub(i as u32);
            i += 1;
            if i >= N {
                r.mt[0] = r.mt[N - 1];
                i = 1;
            }
        }
        r.mt[0] = 0x8000_0000;
        r
    }

    fn init_genrand(&mut self, s: u32) {
        self.mt[0] = s;
        for i in 1..N {
            self.mt[i] = 1812433253u32.wrapping_mul(self.mt[i - 1] ^ (self.mt[i - 1] >> 30)).wrapping_add(i as u32);
        }
        self.idx = N;
    }

    #[inline]
    pub(crate) fn next_u32(&mut self) -> u32 {
        if self.idx >= N {
            for k in 0..N {
                let y = (self.mt[k] & 0x8000_0000) | (self.mt[(k + 1) % N] & 0x7fff_ffff);
                self.mt[k] = self.mt[(k + M) % N] ^ (y >> 1) ^ if y & 1 != 0 { 0x9908_b0df } else { 0 };
            }
            self.idx = 0;
        }
        let mut y = self.mt[self.idx];
        self.idx += 1;
        y ^= y >> 11;
        y ^= (y << 7) & 0x9d2c_5680;
        y ^= (y << 15) & 0xefc6_0000;
        y ^ (y >> 18)
    }

    /// `rng.random()`
    #[inline]
    pub(crate) fn random(&mut self) -> f64 {
        let a = (self.next_u32() >> 5) as f64;
        let b = (self.next_u32() >> 6) as f64;
        (a * 67108864.0 + b) * (1.0 / 9007199254740992.0)
    }

    /// `rng.getrandbits(k)` for 1 ≤ k ≤ 64.
    #[inline]
    pub(crate) fn getrandbits(&mut self, k: u32) -> u64 {
        debug_assert!((1..=64).contains(&k));
        if k <= 32 {
            return (self.next_u32() >> (32 - k)) as u64;
        }
        let lo = self.next_u32() as u64;
        let hi = (self.next_u32() >> (64 - k)) as u64;
        lo | (hi << 32)
    }

    /// `rng.randrange(n)` for n ≥ 1 (Python raises ValueError for n ≤ 0: check before calling).
    #[inline]
    pub(crate) fn randrange(&mut self, n: u64) -> u64 {
        let k = 64 - n.leading_zeros();
        loop {
            let r = self.getrandbits(k);
            if r < n {
                return r;
            }
        }
    }

    /// `rng.sample(range(n), k)` (CPython 3.12 `Random.sample` without counts): the pool branch when an n-list is
    /// smaller than a k-set, else rejection against the set of picks; every draw is `_randbelow` = `randrange`.
    /// Python raises ValueError for k > n: check before calling.
    pub(crate) fn sample_range(&mut self, n: usize, k: usize) -> Vec<usize> {
        debug_assert!(k <= n);
        let mut setsize = 21usize;
        if k > 5 {
            // 4 ** ceil(log(k * 3, 4)); math.log(x, base) = log(x) / log(base)
            let e = (std::hint::black_box((k * 3) as f64).ln() / std::hint::black_box(4.0f64).ln()).ceil();
            setsize = setsize.saturating_add(4usize.saturating_pow(e as u32));
        }
        let mut out = Vec::with_capacity(k);
        if n <= setsize {
            let mut pool: Vec<usize> = (0..n).collect();
            for i in 0..k {
                let j = self.randrange((n - i) as u64) as usize;
                out.push(pool[j]);
                pool[j] = pool[n - i - 1];
            }
        } else {
            let mut seen = std::collections::HashSet::with_capacity(k);
            for _ in 0..k {
                let mut j = self.randrange(n as u64) as usize;
                while seen.contains(&j) {
                    j = self.randrange(n as u64) as usize;
                }
                seen.insert(j);
                out.push(j);
            }
        }
        out
    }

    /// `rng.gauss(mu, sigma)`
    #[inline]
    pub(crate) fn gauss(&mut self, mu: f64, sigma: f64) -> f64 {
        let z = match self.gauss_next.take() {
            Some(z) => z,
            None => {
                let x2pi = self.random() * (2.0 * std::f64::consts::PI);
                let g2rad = (-2.0 * (1.0 - self.random()).ln()).sqrt();
                self.gauss_next = Some(x2pi.sin() * g2rad);
                x2pi.cos() * g2rad
            }
        };
        mu + z * sigma
    }
}

/// Test hook (test_native: the stream equals `random.Random(seed)`). The kinds are drawn in turn, `count` values in
/// all: "random", "gauss" (0, 1), or an integer n as text for `randrange(n)`.
#[pyfunction]
fn _pyrandom_stream(seed: i128, kinds: Vec<String>, count: usize) -> PyResult<Vec<f64>> {
    if kinds.is_empty() {
        return Err(PyValueError::new_err("no kinds"));
    }
    let mut r = PyRandom::new(seed);
    let mut out = Vec::with_capacity(count);
    for i in 0..count {
        out.push(match kinds[i % kinds.len()].as_str() {
            "random" => r.random(),
            "gauss" => r.gauss(0.0, 1.0),
            n => {
                let n: u64 = n.parse().map_err(|_| PyValueError::new_err("bad kind"))?;
                if n == 0 {
                    return Err(PyValueError::new_err("empty range for randrange()"));
                }
                r.randrange(n) as f64
            }
        });
    }
    Ok(out)
}

/// Test hook (test_native_overfit: equals `[rng.sample(range(n), k) for _ in range(times)]` on `random.Random(seed)`).
#[pyfunction]
fn _pyrandom_samples(seed: i128, n: usize, k: usize, times: usize) -> PyResult<Vec<Vec<usize>>> {
    if k > n {
        return Err(PyValueError::new_err("Sample larger than population or is negative"));
    }
    let mut r = PyRandom::new(seed);
    Ok((0..times).map(|_| r.sample_range(n, k)).collect())
}

pub(crate) fn register(m: &Bound<'_, PyModule>) -> PyResult<()> {
    m.add_function(wrap_pyfunction!(_pyrandom_stream, m)?)?;
    m.add_function(wrap_pyfunction!(_pyrandom_samples, m)?)?;
    Ok(())
}
