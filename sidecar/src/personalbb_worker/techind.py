"""Technical indicators for screening (TSCR, SALT technical rules): a Python port of apps/desktop/src/functions/
indicators.ts — decision D3 of docs/openbb-implementation-plan.md: the worker computes indicators for screening, the
browser for charting, and both must give the same numbers.

Parity contract: every function below follows its TypeScript twin step by step — same seeding, same smoothing, same
null rules, same order of floating-point operations — so the results agree to 1e-9 (in practice bit for bit).
apps/desktop/tests/fixtures/indicator-golden.json holds vectors produced by the TypeScript code
(apps/desktop/tests/indicator-golden.test.ts --write, which also records the SHA-256 of indicators.ts) and
sidecar/tests/test_techind.py checks this module against them — and fails when indicators.ts no longer has the hash
the fixture was generated from. Change one side and the other must follow, then regenerate the fixture:
  node --experimental-strip-types --no-warnings tests/indicator-golden.test.ts --write   (in apps/desktop)

Conventions (as in indicators.ts): every output is aligned to its input (same length, index i = bar i), None during
the warm-up and wherever an input is missing (None or not finite). Smoothing: Wilder for RSI/ATR, k = 2/(n+1) for EMA,
population sigma for Bollinger.

Screening helpers with no exported TypeScript twin (rolling_max / rolling_min mirror the private highest()/lowest() of
indicators.ts; vol_avg_prev / vol_zscore are built from sma()/stdev()) are covered by the same golden file, where the
generator derives them from the TypeScript primitives.

Pure functions, stdlib only. Every indicator function (sma … pivots) has a bit-identical Rust twin (sidecar/native,
techind.rs) that runs when the extension is built: see _rs(). The registry, study_params, run_study (one kernel call
per study through the public functions) and the pivot period helpers stay in Python.
"""

import math

from . import native

Num = float | int | None
Series = list[Num]


def is_num(x) -> bool:
    """isNum() of indicators.ts: a finite number (bools are not numbers here)."""
    return x is not None and not isinstance(x, bool) and isinstance(x, (int, float)) and math.isfinite(x)


def _rs(name: str, *args):
    """The Rust twin of techind.<name> (sidecar/native/src/techind.rs, built through native.py) on these arguments, or
    None: extension not built, switched off or built without the kernel, or an input the twin does not take (a series
    holding anything but floats, None and bools — ints keep their Python result types; series of different lengths; a
    period that is not an int in 1..2^31; a float parameter that is not a float or a small int). The Python body after
    the `_rs(...)` line of each function is the reference implementation of its twin: change both together;
    test_native_techind checks that they agree exactly (same floats to the bit, same None, same int outputs)."""
    nat = native.module()
    fn = None if nat is None else getattr(nat, "techind_" + name, None)
    return None if fn is None else fn(*args)


def sma(v: Series, n: int) -> Series:
    """Simple moving average; None while the window is short or holds a missing value."""
    if (r := _rs("sma", v, n)) is not None:
        return r
    total, gaps = 0.0, 0
    out: Series = []
    for i, x in enumerate(v):
        if is_num(x):
            total += x
        else:
            gaps += 1
        if i >= n:
            o = v[i - n]
            if is_num(o):
                total -= o
            else:
                gaps -= 1
        out.append(total / n if i >= n - 1 and gaps == 0 else None)
    return out


def _seeded(v: Series, n: int, step) -> Series:
    """Shared body of ema() and wilder(): seeded with the SMA of the first n numbers; leading Nones are skipped, a
    later None gives None and leaves the state as it was."""
    prev = None
    seen = 0
    seed = 0.0
    out: Series = []
    for x in v:
        if not is_num(x):
            out.append(None)
            continue
        if prev is None:
            seed += x
            seen += 1
            if seen < n:
                out.append(None)
                continue
            prev = seed / n
        else:
            prev = step(x, prev)
        out.append(prev)
    return out


def ema(v: Series, n: int) -> Series:
    """Exponential moving average (k = 2/(n+1)), seeded with the SMA of the first n values."""
    if (r := _rs("ema", v, n)) is not None:
        return r
    k = 2 / (n + 1)
    return _seeded(v, n, lambda x, prev: x * k + prev * (1 - k))


def wilder(v: Series, n: int) -> Series:
    """Wilder's running average (alpha = 1/n), seeded with the SMA of the first n values."""
    if (r := _rs("wilder", v, n)) is not None:
        return r
    return _seeded(v, n, lambda x, prev: (prev * (n - 1) + x) / n)


def stdev(v: Series, n: int) -> Series:
    """Rolling population standard deviation over n values (the Bollinger convention)."""
    if (r := _rs("stdev", v, n)) is not None:
        return r
    m = sma(v, n)
    out: Series = []
    for i, mu in enumerate(m):
        if mu is None:
            out.append(None)
            continue
        s = 0.0
        for j in range(i - n + 1, i + 1):
            s += (v[j] - mu) ** 2
        out.append(math.sqrt(s / n))
    return out


def bollinger(v: Series, n: int = 20, k: float = 2) -> dict[str, Series]:
    """Bollinger bands: SMA(n) +/- k * sigma(n) -> {mid, upper, lower}."""
    if (r := _rs("bollinger", v, n, k)) is not None:
        return r
    mid, sd = sma(v, n), stdev(v, n)
    return {"mid": mid,
            "upper": [None if m is None else m + k * sd[i] for i, m in enumerate(mid)],
            "lower": [None if m is None else m - k * sd[i] for i, m in enumerate(mid)]}


def rsi(v: Series, n: int = 14) -> Series:
    """Wilder's RSI: average gain/loss seeded with the mean of the first n changes, first value at index n. A flat
    window (no loss) gives 100, or 50 when there was no gain either."""
    if (r := _rs("rsi", v, n)) is not None:
        return r
    up: Series = []
    dn: Series = []
    for i, x in enumerate(v):
        if i == 0 or not is_num(x) or not is_num(v[i - 1]):
            up.append(None)
            dn.append(None)
        else:
            up.append(max(x - v[i - 1], 0))
            dn.append(max(v[i - 1] - x, 0))
    g, l = wilder(up, n), wilder(dn, n)
    out: Series = []
    for a, b in zip(g, l):
        if a is None or b is None:
            out.append(None)
        elif b == 0:
            out.append(50 if a == 0 else 100)
        else:
            out.append(100 - 100 / (1 + a / b))
    return out


def macd(v: Series, fast: int = 12, slow: int = 26, sig: int = 9) -> dict[str, Series]:
    """MACD = EMA(fast) - EMA(slow); signal = EMA(sig) of the MACD line; hist = MACD - signal."""
    if (r := _rs("macd", v, fast, slow, sig)) is not None:
        return r
    f, s = ema(v, fast), ema(v, slow)
    line = [None if a is None or s[i] is None else a - s[i] for i, a in enumerate(f)]
    signal = ema(line, sig)
    hist = [None if m is None or signal[i] is None else m - signal[i] for i, m in enumerate(line)]
    return {"macd": line, "signal": signal, "hist": hist}


def true_range(high: Series, low: Series, close: Series) -> Series:
    """True range; the first bar (no previous close) is high - low."""
    if (r := _rs("true_range", high, low, close)) is not None:
        return r
    out: Series = []
    for i in range(len(close)):
        h, lo = high[i], low[i]
        if not is_num(h) or not is_num(lo):
            out.append(None)
            continue
        pc = close[i - 1] if i > 0 else None
        out.append(max(h - lo, abs(h - pc), abs(lo - pc)) if is_num(pc) else h - lo)
    return out


def atr(high: Series, low: Series, close: Series, n: int = 14) -> Series:
    """Average true range (Wilder): first value at index n-1 = mean of the first n true ranges."""
    if (r := _rs("atr", high, low, close, n)) is not None:
        return r
    return wilder(true_range(high, low, close), n)


def rolling_max(v: Series, n: int) -> Series:
    """Highest value of the n bars ending at i (bar i included); None while the window is short or holds a missing
    value (highest() of indicators.ts)."""
    if (r := _rs("rolling_max", v, n)) is not None:
        return r
    out: Series = []
    for i in range(len(v)):
        if i < n - 1:
            out.append(None)
            continue
        m = -math.inf
        for j in range(i - n + 1, i + 1):
            x = v[j]
            if not is_num(x):
                m = None
                break
            if x > m:
                m = x
        out.append(m)
    return out


def rolling_min(v: Series, n: int) -> Series:
    """Lowest value of the n bars ending at i (lowest() of indicators.ts)."""
    if (r := _rs("rolling_min", v, n)) is not None:
        return r
    out: Series = []
    for i in range(len(v)):
        if i < n - 1:
            out.append(None)
            continue
        m = math.inf
        for j in range(i - n + 1, i + 1):
            x = v[j]
            if not is_num(x):
                m = None
                break
            if x < m:
                m = x
        out.append(m)
    return out


def shift(v: Series, k: int = 1) -> Series:
    """The series moved k bars later: out[i] = v[i - k] (None for the first k bars)."""
    return [None] * min(k, len(v)) + list(v[:max(len(v) - k, 0)])


def vol_avg_prev(volume: Series, n: int) -> Series:
    """Average volume of the n sessions BEFORE bar i (bar i excluded): sma(volume, n)[i - 1]."""
    if (r := _rs("vol_avg_prev", volume, n)) is not None:
        return r
    return shift(sma(volume, n), 1)


def vol_ratio(volume: Series, n: int) -> Series:
    """Volume of bar i / average of the n sessions before it; None without volume or with a zero average."""
    if (r := _rs("vol_ratio", volume, n)) is not None:
        return r
    avg = vol_avg_prev(volume, n)
    return [None if not is_num(x) or a is None or a <= 0 else x / a for x, a in zip(volume, avg)]


def vol_zscore(volume: Series, n: int) -> Series:
    """(volume_i - mean of the n sessions before i) / their population sigma; None when sigma is 0 (no variation)."""
    if (r := _rs("vol_zscore", volume, n)) is not None:
        return r
    avg, sd = vol_avg_prev(volume, n), shift(stdev(volume, n), 1)
    return [None if not is_num(x) or a is None or s is None or s == 0 else (x - a) / s
            for x, a, s in zip(volume, avg, sd)]


# ------------------------------------------------------------------ study library (OB-3.1)
# Ports of the study functions at the end of indicators.ts (keltner() … pivots()), same order of operations; a zero
# denominator gives None, never 0, and a series without any positive volume gives all Nones for the volume studies.

def _has_volume(volume) -> bool:
    return bool(volume) and any(is_num(x) and x > 0 for x in volume)


def _nones(n: int) -> Series:
    return [None] * n


def typical_price(high: Series, low: Series, close: Series) -> Series:
    """(h + l + c) / 3; None where any of the three is missing."""
    if (r := _rs("typical_price", high, low, close)) is not None:
        return r
    return [(high[i] + low[i] + c) / 3 if is_num(c) and is_num(high[i]) and is_num(low[i]) else None
            for i, c in enumerate(close)]


def keltner(high: Series, low: Series, close: Series, n: int = 20, atr_n: int = 10, k: float = 2) -> dict[str, Series]:
    """Keltner channels (StockCharts / Raschke): mid = EMA(close, n), bands = mid +/- k * Wilder ATR(atr_n)."""
    if (r := _rs("keltner", high, low, close, n, atr_n, k)) is not None:
        return r
    mid, a = ema(close, n), atr(high, low, close, atr_n)

    def band(sgn):
        return [None if m is None or a[i] is None else m + sgn * k * a[i] for i, m in enumerate(mid)]
    return {"upper": band(1), "mid": mid, "lower": band(-1)}


def donchian(high: Series, low: Series, n: int = 20) -> dict[str, Series]:
    """Donchian channel: n-bar highest high / lowest low (bar i included) and their average."""
    if (r := _rs("donchian", high, low, n)) is not None:
        return r
    upper, lower = rolling_max(high, n), rolling_min(low, n)
    mid = [None if u is None or lower[i] is None else (u + lower[i]) / 2 for i, u in enumerate(upper)]
    return {"upper": upper, "mid": mid, "lower": lower}


def envelope(close: Series, n: int = 20, pct: float = 2.5) -> dict[str, Series]:
    """Moving-average envelope (Bloomberg MAE): mid = SMA(close, n), bands = mid * (1 +/- pct / 100)."""
    mid, f = sma(close, n), pct / 100
    return {"upper": [None if m is None else m * (1 + f) for m in mid], "mid": mid,
            "lower": [None if m is None else m * (1 - f) for m in mid]}


def supertrend(high: Series, low: Series, close: Series, n: int = 10, mult: float = 3) -> dict[str, Series]:
    """Supertrend (the usual TradingView form, first bar counted as a down trend) -> {line, up, down, trend}."""
    if (r := _rs("supertrend", high, low, close, n, mult)) is not None:
        return r
    a = atr(high, low, close, n)
    ln = len(close)
    line, up, down, trend = _nones(ln), _nones(ln), _nones(ln), _nones(ln)
    fu = fl = pc = 0.0
    d = 0
    for i in range(ln):
        h, lo, c, x = high[i], low[i], close[i], a[i]
        if not is_num(h) or not is_num(lo) or not is_num(c) or x is None:
            continue
        hl2 = (h + lo) / 2
        bu, bl = hl2 + mult * x, hl2 - mult * x
        if d == 0:
            fu, fl, d = bu, bl, -1
        else:
            fu = bu if bu < fu or pc > fu else fu
            fl = bl if bl > fl or pc < fl else fl
            d = (1 if c > fu else -1) if d == -1 else (-1 if c < fl else 1)
        pc = c
        v = fl if d == 1 else fu
        line[i], trend[i] = v, d
        if d == 1:
            up[i] = v
        else:
            down[i] = v
    return {"line": line, "up": up, "down": down, "trend": trend}


def psar(high: Series, low: Series, step: float = 0.02, max_af: float = 0.2) -> dict[str, Series]:
    """Wilder's parabolic SAR with TA-Lib's start (psar() of indicators.ts) -> {sar, trend}; a missing bar restarts. A
    step above the maximum is cut to the maximum (TA-Lib: the starting acceleration and the increment)."""
    if (r := _rs("psar", high, low, step, max_af)) is not None:
        return r
    ln = len(high)
    sar, trend = _nones(ln), _nones(ln)
    st = min(step, max_af)
    is_long, live = True, False
    s = ep = nh = nl = 0.0
    af = st
    for i in range(ln):
        h, lo = high[i], low[i]
        if not is_num(h) or not is_num(lo):
            live = False
            continue
        if not live:
            ph0 = high[i - 1] if i > 0 else None
            pl0 = low[i - 1] if i > 0 else None
            if not is_num(ph0) or not is_num(pl0):
                continue
            up_move, dn_move = h - ph0, pl0 - lo
            is_long = not (dn_move > 0 and dn_move > up_move)
            if is_long:
                ep, s = h, pl0
            else:
                ep, s = lo, ph0
            af, live, nh, nl = st, True, h, lo
        pl, ph = nl, nh
        nl, nh = lo, h
        if is_long:
            if nl <= s:
                is_long, s = False, ep
                if s < ph:
                    s = ph
                if s < nh:
                    s = nh
                sar[i] = s
                af, ep = st, nl
                s = s + af * (ep - s)
                if s < ph:
                    s = ph
                if s < nh:
                    s = nh
            else:
                sar[i] = s
                if nh > ep:
                    ep = nh
                    af += st
                    if af > max_af:
                        af = max_af
                s = s + af * (ep - s)
                if s > pl:
                    s = pl
                if s > nl:
                    s = nl
        elif nh >= s:
            is_long, s = True, ep
            if s > pl:
                s = pl
            if s > nl:
                s = nl
            sar[i] = s
            af, ep = st, nh
            s = s + af * (ep - s)
            if s > pl:
                s = pl
            if s > nl:
                s = nl
        else:
            sar[i] = s
            if nl < ep:
                ep = nl
                af += st
                if af > max_af:
                    af = max_af
            s = s + af * (ep - s)
            if s < ph:
                s = ph
            if s < nh:
                s = nh
        trend[i] = 1 if is_long else -1
    return {"sar": sar, "trend": trend}


def cci(high: Series, low: Series, close: Series, n: int = 20, c: float = 0.015) -> Series:
    """Lambert's CCI: (TP - SMA(TP)) / (c * mean absolute deviation from that SMA); None without deviation."""
    if (r := _rs("cci", high, low, close, n, c)) is not None:
        return r
    tp = typical_price(high, low, close)
    m = sma(tp, n)
    out: Series = []
    for i, x in enumerate(tp):
        mu = m[i]
        if mu is None or x is None:
            out.append(None)
            continue
        d = 0.0
        for j in range(i - n + 1, i + 1):
            d += abs(tp[j] - mu)
        d = d / n
        out.append(None if d <= 1e-12 * max(1, abs(mu)) else (x - mu) / (c * d))
    return out


def williams_r(high: Series, low: Series, close: Series, n: int = 14) -> Series:
    """Williams %R: -100 * (HH - C) / (HH - LL) over n bars; None when the window has no range."""
    if (r := _rs("williams_r", high, low, close, n)) is not None:
        return r
    hh, ll = rolling_max(high, n), rolling_min(low, n)
    out: Series = []
    for i, c in enumerate(close):
        if i < n - 1 or not is_num(c) or hh[i] is None or ll[i] is None or hh[i] == ll[i]:
            out.append(None)
        else:
            out.append((-100 * (hh[i] - c)) / (hh[i] - ll[i]))
    return out


def mfi(high: Series, low: Series, close: Series, volume: Series | None, n: int = 14) -> Series:
    """Money Flow Index (Quong & Soudack): 100 * positive / (positive + negative) money flow over n bars."""
    if (r := _rs("mfi", high, low, close, volume, n)) is not None:
        return r
    if not _has_volume(volume):
        return _nones(len(close))
    tp = typical_price(high, low, close)

    def flow(sgn):
        out: Series = []
        for i, x in enumerate(tp):
            p = tp[i - 1] if i > 0 else None
            v = volume[i]
            if x is None or p is None or not is_num(v):
                out.append(None)
            else:
                out.append(x * v if (x > p if sgn > 0 else x < p) else 0)
        return out
    pos, neg = flow(1), flow(-1)
    out: Series = []
    for i in range(len(close)):
        if i < n:
            out.append(None)
            continue
        p = q = 0.0
        ok = True
        for j in range(i - n + 1, i + 1):
            a, b = pos[j], neg[j]
            if a is None or b is None:
                ok = False
                break
            p += a
            q += b
        out.append(None if not ok or p + q == 0 else (100 * p) / (p + q))
    return out


def _money_flow_volume(high: Series, low: Series, close: Series, volume: Series) -> Series:
    out: Series = []
    for i, c in enumerate(close):
        h, lo, v = high[i], low[i], volume[i]
        if not is_num(c) or not is_num(h) or not is_num(lo) or not is_num(v):
            out.append(None)
            continue
        r = h - lo
        out.append((0 if r == 0 else ((c - lo) - (h - c)) / r) * v)
    return out


def cmf(high: Series, low: Series, close: Series, volume: Series | None, n: int = 20) -> Series:
    """Chaikin Money Flow: sum of money flow volume / sum of volume over n bars."""
    if (r := _rs("cmf", high, low, close, volume, n)) is not None:
        return r
    if not _has_volume(volume):
        return _nones(len(close))
    mf = _money_flow_volume(high, low, close, volume)
    out: Series = []
    for i in range(len(close)):
        if i < n - 1:
            out.append(None)
            continue
        f = vs = 0.0
        ok = True
        for j in range(i - n + 1, i + 1):
            x, v = mf[j], volume[j]
            if x is None or not is_num(v):
                ok = False
                break
            f += x
            vs += v
        out.append(None if not ok or vs == 0 else f / vs)
    return out


def acc_dist(high: Series, low: Series, close: Series, volume: Series | None) -> Series:
    """Chaikin's accumulation/distribution line (running sum of money flow volume; a missing bar is None)."""
    if (r := _rs("acc_dist", high, low, close, volume)) is not None:
        return r
    if not _has_volume(volume):
        return _nones(len(close))
    acc = 0.0
    out: Series = []
    for x in _money_flow_volume(high, low, close, volume):
        if x is None:
            out.append(None)
        else:
            acc += x
            out.append(acc)
    return out


def chaikin_osc(high: Series, low: Series, close: Series, volume: Series | None, fast: int = 3, slow: int = 10) -> Series:
    """Chaikin oscillator: EMA(fast) - EMA(slow) of the A/D line."""
    if (r := _rs("chaikin_osc", high, low, close, volume, fast, slow)) is not None:
        return r
    ad = acc_dist(high, low, close, volume)
    f, s = ema(ad, fast), ema(ad, slow)
    return [None if a is None or s[i] is None else a - s[i] for i, a in enumerate(f)]


def aroon(high: Series, low: Series, n: int = 25) -> dict[str, Series]:
    """Aroon (Chande) over n periods, a window of n + 1 bars, ties to the most recent bar -> {up, down, osc}."""
    if (r := _rs("aroon", high, low, n)) is not None:
        return r
    ln = len(high)
    up, down, osc = _nones(ln), _nones(ln), _nones(ln)
    for i in range(n, ln):
        hi, lo, hi_at, lo_at, ok = -math.inf, math.inf, -1, -1, True
        for j in range(i - n, i + 1):
            h, lw = high[j], low[j]
            if not is_num(h) or not is_num(lw):
                ok = False
                break
            if h >= hi:
                hi, hi_at = h, j
            if lw <= lo:
                lo, lo_at = lw, j
        if not ok:
            continue
        u, d = (100 * (n - (i - hi_at))) / n, (100 * (n - (i - lo_at))) / n
        up[i], down[i], osc[i] = u, d, u - d
    return {"up": up, "down": down, "osc": osc}


def vortex(high: Series, low: Series, close: Series, n: int = 14) -> dict[str, Series]:
    """Vortex (Botes & Siepman): VI+ = sum|H - prev L| / sum TR, VI- = sum|L - prev H| / sum TR over n bars."""
    if (r := _rs("vortex", high, low, close, n)) is not None:
        return r
    ln = len(close)
    vp, vm, tr = _nones(ln), _nones(ln), _nones(ln)
    for i in range(1, ln):
        h, lo, ph, pl, pc = high[i], low[i], high[i - 1], low[i - 1], close[i - 1]
        if not all(is_num(x) for x in (h, lo, ph, pl, pc)):
            continue
        vp[i], vm[i] = abs(h - pl), abs(lo - ph)
        tr[i] = max(h - lo, abs(h - pc), abs(lo - pc))
    plus, minus = _nones(ln), _nones(ln)
    for i in range(n, ln):
        sp = sm = st = 0.0
        ok = True
        for j in range(i - n + 1, i + 1):
            a, b, c = vp[j], vm[j], tr[j]
            if a is None or b is None or c is None:
                ok = False
                break
            sp += a
            sm += b
            st += c
        if not ok or st == 0:
            continue
        plus[i], minus[i] = sp / st, sm / st
    return {"plus": plus, "minus": minus}


def roc(v: Series, n: int = 12) -> Series:
    """Rate of change in %: 100 * (x - x[n ago]) / x[n ago]; None when the old value is 0 or missing."""
    if (r := _rs("roc", v, n)) is not None:
        return r
    out: Series = []
    for i, x in enumerate(v):
        p = v[i - n] if i >= n else None
        out.append(None if i < n or not is_num(x) or not is_num(p) or p == 0 else (100 * (x - p)) / p)
    return out


def trix(close: Series, n: int = 15, sig: int = 9) -> dict[str, Series]:
    """TRIX (Hutson): 1-bar % change of the triple EMA(n); signal = EMA(sig) of it."""
    if (r := _rs("trix", close, n, sig)) is not None:
        return r
    e3 = ema(ema(ema(close, n), n), n)
    tx: Series = []
    for i, x in enumerate(e3):
        p = e3[i - 1] if i > 0 else None
        tx.append(None if x is None or p is None or p == 0 else (100 * (x - p)) / p)
    return {"trix": tx, "signal": ema(tx, sig)}


def kst(close: Series, r1: int = 10, r2: int = 15, r3: int = 20, r4: int = 30, s1: int = 10, s2: int = 10,
        s3: int = 10, s4: int = 15, sig: int = 9) -> dict[str, Series]:
    """Know Sure Thing (Pring): 1*SMA(ROC r1) + 2*SMA(ROC r2) + 3*SMA(ROC r3) + 4*SMA(ROC r4); signal = SMA(sig)."""
    if (r := _rs("kst", close, r1, r2, r3, r4, s1, s2, s3, s4, sig)) is not None:
        return r
    a, b, c, d = sma(roc(close, r1), s1), sma(roc(close, r2), s2), sma(roc(close, r3), s3), sma(roc(close, r4), s4)
    k = [None if x is None or b[i] is None or c[i] is None or d[i] is None else x + 2 * b[i] + 3 * c[i] + 4 * d[i]
         for i, x in enumerate(a)]
    return {"kst": k, "signal": sma(k, sig)}


def stoch_rsi(close: Series, rsi_n: int = 14, n: int = 14, k: int = 3, d: int = 3) -> dict[str, Series]:
    """Stochastic RSI (Chande & Kroll) x 100: %K = SMA(k) of it, %D = SMA(d) of %K; None when RSI did not move."""
    if (r := _rs("stoch_rsi", close, rsi_n, n, k, d)) is not None:
        return r
    r = rsi(close, rsi_n)
    hh, ll = rolling_max(r, n), rolling_min(r, n)
    raw: Series = []
    for i, x in enumerate(r):
        if x is None or i < n - 1 or hh[i] is None or ll[i] is None or hh[i] == ll[i]:
            raw.append(None)
        else:
            raw.append((100 * (x - ll[i])) / (hh[i] - ll[i]))
    kk = sma(raw, k) if k > 1 else raw
    return {"k": kk, "d": sma(kk, d)}


def kama(close: Series, n: int = 10, fast: int = 2, slow: int = 30) -> Series:
    """Kaufman's adaptive moving average, seeded with the previous close (first value at index n). A window with no
    move at all takes ER 0 (TA-Lib: 1), like kama() of indicators.ts."""
    if (r := _rs("kama", close, n, fast, slow)) is not None:
        return r
    fsc, ssc = 2 / (fast + 1), 2 / (slow + 1)
    prev = None
    out: Series = []
    for i, c in enumerate(close):
        if i < n or not is_num(c) or not is_num(close[i - n]):
            out.append(None)
            continue
        p0 = close[i - n]
        vol = 0.0
        ok = True
        for j in range(i - n + 1, i + 1):
            a, b = close[j], close[j - 1]
            if not is_num(a) or not is_num(b):
                ok = False
                break
            vol += abs(a - b)
        if not ok:
            out.append(None)
            continue
        er = 0 if vol == 0 else abs(c - p0) / vol
        s = er * (fsc - ssc) + ssc
        base = close[i - 1] if prev is None else prev
        prev = base + s * s * (c - base)
        out.append(prev)
    return out


def ppo(v: Series, fast: int = 12, slow: int = 26, sig: int = 9) -> dict[str, Series]:
    """Percentage price oscillator (Appel): 100 * (EMA fast - EMA slow) / EMA slow; signal = EMA(sig); hist."""
    if (r := _rs("ppo", v, fast, slow, sig)) is not None:
        return r
    f, s = ema(v, fast), ema(v, slow)
    line = [None if a is None or s[i] is None or s[i] == 0 else (100 * (a - s[i])) / s[i] for i, a in enumerate(f)]
    signal = ema(line, sig)
    hist = [None if m is None or signal[i] is None else m - signal[i] for i, m in enumerate(line)]
    return {"ppo": line, "signal": signal, "hist": hist}


def _pivot_ref(prev: dict | None):
    """(high, low, close) of the period before the first bar given to pivots(), or None (prev missing or incomplete)."""
    if prev and is_num(prev.get("high")) and is_num(prev.get("low")) and is_num(prev.get("close")):
        return (prev["high"], prev["low"], prev["close"])
    return None


def pivots(high: Series, low: Series, close: Series, keys=None, fib: bool = False, prev: dict | None = None,
           first_complete: bool = False) -> dict[str, Series]:
    """Floor pivots (classic, or Fibonacci with fib=True) from the previous period's H, L, C; keys give each bar's
    period (None: every bar its own). None through the first two periods and after a period with a missing bar, unless
    first_complete (the first bar opens its period: the first period is a reference for the second) or prev ({high,
    low, close} of the period before the first bar, which gives the first period its levels and implies
    first_complete) — PivotStart of indicators.ts."""
    ln = len(close)
    ref = _pivot_ref(prev)
    if (r := _rs("pivots", high, low, close, keys, fib, ref, first_complete)) is not None:
        return r
    out = {k: _nones(ln) for k in ("p", "r1", "r2", "r3", "s1", "s2", "s3")}
    key = None
    groups, ok = 0, True
    ch, cl, cc = -math.inf, math.inf, 0.0
    complete0 = bool(first_complete) or ref is not None
    for i in range(ln):
        k = keys[i] if keys is not None else i
        if i > 0 and k != key:
            groups += 1
            ref = (ch, cl, cc) if (groups > 1 or complete0) and ok else None
            ok, ch, cl = True, -math.inf, math.inf
        key = k
        h, lo, c = high[i], low[i], close[i]
        if is_num(h) and is_num(lo) and is_num(c):
            if h > ch:
                ch = h
            if lo < cl:
                cl = lo
            cc = c
        else:
            ok = False
        if ref is None:
            continue
        H, L, C = ref
        P = (H + L + C) / 3
        R = H - L
        out["p"][i] = P
        if fib:
            out["r1"][i], out["r2"][i], out["r3"][i] = P + 0.382 * R, P + 0.618 * R, P + R
            out["s1"][i], out["s2"][i], out["s3"][i] = P - 0.382 * R, P - 0.618 * R, P - R
        else:
            out["r1"][i], out["s1"][i] = 2 * P - L, 2 * P - H
            out["r2"][i], out["s2"][i] = P + R, P - R
            out["r3"][i], out["s3"][i] = H + 2 * (P - L), L - 2 * (H - P)
    return out


def _median_gap(times) -> float:
    """medianGap() of studyregistry.ts: median positive gap of the last 60 times (seconds, or days for ISO dates)."""
    recent = [x if _is_time_num(x) else _iso_days(x) for x in times[-60:]]
    gaps = sorted(g for g in (b - a for a, b in zip(recent, recent[1:])) if g > 0)
    return gaps[len(gaps) // 2] if gaps else 0


def _is_time_num(x) -> bool:
    return isinstance(x, (int, float)) and not isinstance(x, bool)


def _iso_date(x):
    import datetime as _dt
    try:
        return _dt.date.fromisoformat(str(x)[:10])
    except ValueError:
        return None


def _iso_days(x) -> float:
    d = _iso_date(x)
    return d.toordinal() - 719163 if d else math.nan  # days since 1970-01-01 (Date.parse / 86400000)


def _week_of(k):
    """weekOf() of studyregistry.ts: the Monday of a session key (ISO date or day number since 1970-01-01)."""
    import datetime as _dt
    import re as _re
    if _is_time_num(k):
        return k - ((k + 3) % 7)
    if not _re.fullmatch(r"\d{4}-\d{2}-\d{2}", str(k)):
        return k
    d = _iso_date(k)
    if d is None:
        return k
    return (d - _dt.timedelta(days=d.weekday())).isoformat()


def _week_year(x) -> str:
    """weekYear() of studyregistry.ts: the year of the week's Thursday (ISO 8601)."""
    import datetime as _dt
    d = _iso_date(x)
    if d is None:
        return str(x)[:4]
    return str((d + _dt.timedelta(days=3 - d.weekday())).year)


def pivot_periods(times, session=None) -> dict:
    """pivotPeriods() of studyregistry.ts -> {"unit", "keys"}: each bar's period for the pivots (StockCharts'
    convention). Epoch-second bars take their session (or the UTC day), or the Monday of its week when the bars are 30
    minutes or longer; dated bars the month (daily), the year of the week's Thursday (weekly: median gap of 6+ days) or
    the year (monthly: 25+ days)."""
    times = list(times)
    if not times:
        return {"unit": "bar", "keys": []}
    if _is_time_num(times[0]):
        days = list(session) if session is not None else [math.floor(x / 86400) for x in times]
        if _median_gap(times) >= 1800:
            return {"unit": "week", "keys": [_week_of(k) for k in days]}
        return {"unit": "day", "keys": days}
    if session is not None:
        return {"unit": "day", "keys": list(session)}
    g = _median_gap(times)
    if g >= 25:
        return {"unit": "year", "keys": [str(x)[:4] for x in times]}
    if g >= 6:
        return {"unit": "year", "keys": [_week_year(x) for x in times]}
    return {"unit": "month", "keys": [str(x)[:7] for x in times]}


def pivot_keys(times, session=None) -> list:
    """The keys of pivot_periods() (pivotKeys() of studyregistry.ts)."""
    return pivot_periods(times, session)["keys"]


# ------------------------------------------------------------------ study registry (OB-3.2), worker side
# The machine part of apps/desktop/src/functions/studyregistry.ts (id, names, group/pane, volume need, parameters with
# bounds, outputs, warm-up at the defaults, techind function): what TSCR, SALT, W columns, FLDS and ASK can read in the
# worker. test_techind checks it field by field against the registry exported in the golden fixture.

def _p(key, default, lo, hi, is_int=True):
    return {"key": key, "default": default, "min": lo, "max": hi, "int": is_int}


def _s(sid, label, label_en, group, pane, needs_volume, builtin, params, outputs, warmup, py, levels=()):
    return {"id": sid, "label": label, "label_en": label_en, "group": group, "pane": pane, "needs_volume": needs_volume,
            "builtin": builtin, "params": params, "outputs": list(outputs), "levels": list(levels), "warmup": warmup,
            "py": py}


_PIV = ("p", "r1", "r2", "r3", "s1", "s2", "s3")

STUDIES: list[dict] = [
    _s("MA", "MA", "MA", "overlay", "price", False, True,
       [_p("n1", 20, 1, 1000), _p("n2", 50, 1, 1000), _p("n3", 200, 1, 1000)], ("n1", "n2", "n3"), 199, "sma"),
    _s("EMA", "EMA", "EMA", "overlay", "price", False, True, [_p("n1", 9, 1, 1000), _p("n2", 21, 1, 1000)],
       ("n1", "n2"), 20, "ema"),
    _s("BB", "BB", "BB", "overlay", "price", False, True, [_p("n", 20, 2, 500), _p("k", 2, 0.1, 10, False)],
       ("mid", "upper", "lower"), 19, "bollinger"),
    _s("VWAP", "VWAP", "VWAP", "overlay", "price", True, True, [_p("n", 20, 1, 500)], ("vwap",), 19, None),
    _s("ICHI", "Ichimoku", "Ichimoku", "overlay", "price", False, True,
       [_p("tenkan", 9, 1, 500), _p("kijun", 26, 1, 500), _p("senkou", 52, 1, 500)],
       ("tenkan", "kijun", "senkouA", "senkouB", "chikou"), 51, None),
    _s("VAP", "VAP", "VAP", "overlay", "price", True, True, [_p("bins", 24, 4, 200)], (), 0, None),
    _s("GARCH", "Bandas GARCH", "GARCH bands", "overlay", "price", False, True,
       [_p("z1", 1, 0.1, 5, False), _p("z2", 2, 0.1, 5, False)], (), None, None),
    _s("RSI", "IFR", "RSI", "osc", "own", False, True, [_p("n", 14, 2, 500)], ("rsi",), 14, "rsi", (70, 30)),
    _s("MACD", "MACD", "MACD", "osc", "own", False, True,
       [_p("fast", 12, 1, 500), _p("slow", 26, 2, 500), _p("signal", 9, 1, 500)], ("hist", "macd", "signal"), 33, "macd"),
    _s("STOCH", "Estoc.", "Stoch.", "osc", "own", False, True,
       [_p("k", 14, 1, 500), _p("d", 3, 1, 100), _p("smooth", 3, 1, 100)], ("k", "d"), 17, None, (80, 20)),
    _s("ADX", "ADX", "ADX", "osc", "own", False, True, [_p("n", 14, 2, 500)], ("adx", "plus", "minus"), 27, None),
    _s("ATR", "ATR", "ATR", "osc", "own", False, True, [_p("n", 14, 1, 500)], ("atr",), 13, "atr"),
    _s("OBV", "OBV", "OBV", "osc", "own", True, True, [], ("obv",), 0, None),
    _s("KC", "Keltner", "Keltner", "overlay", "price", False, False,
       [_p("n", 20, 1, 500), _p("atrN", 10, 1, 500), _p("k", 2, 0.1, 10, False)], ("upper", "mid", "lower"), 19, "keltner"),
    _s("DC", "Donchian", "Donchian", "overlay", "price", False, False, [_p("n", 20, 1, 500)], ("upper", "mid", "lower"), 19,
       "donchian"),
    _s("MAE", "Envelope", "Envelope", "overlay", "price", False, False, [_p("n", 20, 1, 500), _p("pct", 2.5, 0.1, 50, False)],
       ("upper", "mid", "lower"), 19, "envelope"),
    _s("SUPERT", "Supertrend", "Supertrend", "overlay", "price", False, False,
       [_p("n", 10, 1, 500), _p("mult", 3, 0.1, 20, False)], ("line", "up", "down", "trend"), 9, "supertrend"),
    _s("PSAR", "SAR parabólico", "Parabolic SAR", "overlay", "price", False, False,
       [_p("step", 0.02, 0.001, 0.5, False), _p("max", 0.2, 0.01, 1, False)], ("sar", "trend"), 1, "psar"),
    _s("KAMA", "KAMA", "KAMA", "overlay", "price", False, False,
       [_p("n", 10, 1, 500), _p("fast", 2, 1, 100), _p("slow", 30, 2, 500)], ("kama",), 10, "kama"),
    _s("PIVOT", "Pivôs", "Pivots", "overlay", "price", False, False, [], _PIV, None, "pivots"),
    _s("FIBPIV", "Pivôs Fib.", "Fib. pivots", "overlay", "price", False, False, [], _PIV, None, "pivots"),
    _s("CCI", "CCI", "CCI", "osc", "own", False, False, [_p("n", 20, 2, 500), _p("c", 0.015, 0.001, 1, False)], ("cci",), 19,
       "cci", (100, -100)),
    _s("WILLR", "Williams %R", "Williams %R", "osc", "own", False, False, [_p("n", 14, 1, 500)], ("wr",), 13, "williams_r",
       (-20, -80)),
    _s("MFI", "MFI", "MFI", "osc", "own", True, False, [_p("n", 14, 1, 500)], ("mfi",), 14, "mfi", (80, 20)),
    _s("CMF", "CMF", "CMF", "osc", "own", True, False, [_p("n", 20, 1, 500)], ("cmf",), 19, "cmf", (0,)),
    _s("AD", "Acum./Distr.", "Accum./Dist.", "osc", "own", True, False, [], ("ad",), 0, "acc_dist"),
    _s("CHO", "Chaikin osc.", "Chaikin osc.", "osc", "own", True, False, [_p("fast", 3, 1, 100), _p("slow", 10, 2, 200)],
       ("cho",), 9, "chaikin_osc", (0,)),
    _s("AROON", "Aroon", "Aroon", "osc", "own", False, False, [_p("n", 25, 1, 500)], ("up", "down"), 25, "aroon", (70, 30)),
    _s("AROONOSC", "Aroon osc.", "Aroon osc.", "osc", "own", False, False, [_p("n", 25, 1, 500)], ("osc",), 25, "aroon", (0,)),
    _s("VTX", "Vortex", "Vortex", "osc", "own", False, False, [_p("n", 14, 1, 500)], ("plus", "minus"), 14, "vortex", (1,)),
    _s("TRIX", "TRIX", "TRIX", "osc", "own", False, False, [_p("n", 15, 1, 500), _p("sig", 9, 1, 100)], ("trix", "signal"),
       51, "trix", (0,)),
    _s("KST", "KST", "KST", "osc", "own", False, False,
       [_p("r1", 10, 1, 500), _p("r2", 15, 1, 500), _p("r3", 20, 1, 500), _p("r4", 30, 1, 500), _p("s1", 10, 1, 500),
        _p("s2", 10, 1, 500), _p("s3", 10, 1, 500), _p("s4", 15, 1, 500), _p("sig", 9, 1, 100)],
       ("kst", "signal"), 52, "kst", (0,)),
    _s("STOCHRSI", "StochRSI", "StochRSI", "osc", "own", False, False,
       [_p("rsiN", 14, 2, 500), _p("n", 14, 1, 500), _p("k", 3, 1, 100), _p("d", 3, 1, 100)], ("k", "d"), 31, "stoch_rsi",
       (80, 20)),
    _s("ROC", "ROC", "ROC", "osc", "own", False, False, [_p("n", 12, 1, 500)], ("roc",), 12, "roc", (0,)),
    _s("PPO", "PPO", "PPO", "osc", "own", False, False,
       [_p("fast", 12, 1, 500), _p("slow", 26, 2, 500), _p("sig", 9, 1, 100)], ("hist", "ppo", "signal"), 33, "ppo", (0,)),
]

# The text of each registry entry (studyCatalogue() of studyregistry.ts), for ASK / FLDS / W columns: description,
# reference definition, ALGO note, parameter names and output names / drawing styles. Generated from the golden fixture
# and checked against it by test_techind (StudyRegistryTest): edit studyregistry.ts first, regenerate, then mirror here.
# id: (pt, en, ref, algo, ((param, pt, en), ...), ((output, pt, en, style), ...))
_TEXT = {
    'MA': (
        'Médias móveis simples 20 / 50 / 200',
        'Simple moving averages 20 / 50 / 200',
        'Arithmetic mean of n closes',
        'SMA: same',
        (('n1', 'Média 1', 'Average 1'), ('n2', 'Média 2', 'Average 2'), ('n3', 'Média 3', 'Average 3')),
        (('n1', 'MA 1', 'MA 1', 'line'), ('n2', 'MA 2', 'MA 2', 'line'), ('n3', 'MA 3', 'MA 3', 'line'))),
    'EMA': (
        'Médias móveis exponenciais 9 / 21',
        'Exponential moving averages 9 / 21',
        'k = 2/(n+1), seeded with the SMA of the first n',
        'LEAN seeds with the first value (not the SMA): differs over the first ~3n bars',
        (('n1', 'Média 1', 'Average 1'), ('n2', 'Média 2', 'Average 2')),
        (('n1', 'EMA 1', 'EMA 1', 'line'), ('n2', 'EMA 2', 'EMA 2', 'line'))),
    'BB': (
        'Bandas de Bollinger (20, 2σ)',
        'Bollinger bands (20, 2σ)',
        'Bollinger: SMA(n) ± k·population σ',
        'BB: same (population σ)',
        (('n', 'Períodos', 'Periods'), ('k', 'Desvios', 'Std devs')),
        (('mid', 'Média', 'Middle', 'line'), ('upper', 'Superior', 'Upper', 'line'), ('lower', 'Inferior', 'Lower', 'line'))),
    'VWAP': (
        'Preço médio ponderado por volume (intraday: do dia; diário: 20 barras)',
        'Volume-weighted average price (intraday: session; daily: 20 bars)',
        'Volume-weighted typical price; intraday restarts every session',
        'LEAN VWAP: rolling window; without volume it returns the typical price (here: null)',
        (('n', 'Períodos', 'Periods'),),
        (('vwap', 'VWAP', 'VWAP', 'line'),)),
    'ICHI': (
        'Ichimoku 9/26/52: tenkan, kijun, nuvem (26 à frente) e chikou',
        'Ichimoku 9/26/52: tenkan, kijun, cloud (26 ahead) and chikou',
        'Hosoda: midpoints of the 9/26/52-bar ranges, cloud 26 bars ahead',
        None,
        (('tenkan', 'Tenkan', 'Tenkan'), ('kijun', 'Kijun', 'Kijun'), ('senkou', 'Senkou B', 'Senkou B')),
        (('tenkan', 'Tenkan', 'Tenkan', 'line'), ('kijun', 'Kijun', 'Kijun', 'line'), ('senkouA', 'Senkou A', 'Senkou A', 'line'), ('senkouB', 'Senkou B', 'Senkou B', 'line'), ('chikou', 'Chikou', 'Chikou', 'line'))),
    'VAP': (
        'Volume por preço das barras visíveis (POC e área de valor 70%)',
        'Volume at price of the visible bars (POC and 70% value area)',
        "Volume profile: each bar's volume spread over its range",
        None,
        (('bins', 'Faixas', 'Rows'),),
        ()),
    'GARCH': (
        'Bandas de vol GARCH(1,1): fech. anterior × (1 ± z·σ/√252), z = 1 e 2 (só diário)',
        'GARCH(1,1) vol bands: previous close × (1 ± z·σ/√252), z = 1 and 2 (daily only)',
        "The worker's GARCH(1,1) fit (/api/garch, garch.py)",
        None,
        (('z1', 'z 1', 'z 1'), ('z2', 'z 2', 'z 2')),
        ()),
    'RSI': (
        'IFR / RSI 14 (Wilder), níveis 70 / 30',
        'RSI 14 (Wilder), levels 70 / 30',
        'Wilder 1978, Wilder averages',
        'RSI: same; a window with no gain and no loss is 50 here (LEAN: 100)',
        (('n', 'Períodos', 'Periods'),),
        (('rsi', 'IFR', 'RSI', 'line'),)),
    'MACD': (
        'MACD 12/26/9: linha, sinal e histograma',
        'MACD 12/26/9: line, signal and histogram',
        'Appel: EMA(12) − EMA(26), signal EMA(9)',
        'LEAN MACD seeds its EMAs with the first value',
        (('fast', 'Rápida', 'Fast'), ('slow', 'Lenta', 'Slow'), ('signal', 'Sinal', 'Signal')),
        (('hist', 'Histograma', 'Histogram', 'histogram'), ('macd', 'MACD', 'MACD', 'line'), ('signal', 'Sinal', 'Signal', 'line'))),
    'STOCH': (
        'Estocástico lento 14/3/3, níveis 80 / 20',
        'Slow stochastic 14/3/3, levels 80 / 20',
        'Lane: slow stochastic',
        'LEAN STO: a window without range gives 0 (here: null)',
        (('k', '%K', '%K'), ('d', '%D', '%D'), ('smooth', 'Suavização', 'Smoothing')),
        (('k', '%K', '%K', 'line'), ('d', '%D', '%D', 'line'))),
    'ADX': (
        'ADX 14 com +DI / −DI (força da tendência)',
        'ADX 14 with +DI / −DI (trend strength)',
        'Wilder 1978: DMI/ADX with Wilder sums',
        'LEAN ADX returns partial DX averages during the warm-up (here: null until 2n−1)',
        (('n', 'Períodos', 'Periods'),),
        (('adx', 'ADX', 'ADX', 'line'), ('plus', '+DI', '+DI', 'line'), ('minus', '−DI', '−DI', 'line'))),
    'ATR': (
        'Amplitude média verdadeira 14 (Wilder)',
        'Average true range 14 (Wilder)',
        'Wilder 1978',
        'ATR: same (Wilder)',
        (('n', 'Períodos', 'Periods'),),
        (('atr', 'ATR', 'ATR', 'line'),)),
    'OBV': (
        'Saldo de volume (on-balance volume)',
        'On-balance volume',
        'Granville 1963',
        "LEAN OBV starts at the first bar's volume (here: 0): same shape, shifted level",
        (),
        (('obv', 'OBV', 'OBV', 'line'),)),
    'KC': (
        'Canais de Keltner: EMA 20 ± 2 × ATR 10',
        'Keltner channels: EMA 20 ± 2 × ATR 10',
        "StockCharts / Linda Raschke: EMA(20) ± 2·Wilder ATR(10) (not Chester Keltner's 1960 original: 10-day SMA of the typical price ± the 10-day average of H − L)",
        'LEAN KeltnerChannels: SIMPLE average(20) ± 1.5 × ATR(20) smoothed with a simple average',
        (('n', 'Períodos', 'Periods'), ('atrN', 'Períodos ATR', 'ATR periods'), ('k', 'Múltiplo do ATR', 'ATR multiple')),
        (('upper', 'Superior', 'Upper', 'line'), ('mid', 'Média', 'Middle', 'line'), ('lower', 'Inferior', 'Lower', 'line'))),
    'DC': (
        'Canal de Donchian: máxima e mínima de 20 barras e o meio',
        'Donchian channel: 20-bar high and low and the middle',
        'Donchian: n-bar high/low including the current bar',
        'LEAN DonchianChannel: same (current value = middle)',
        (('n', 'Períodos', 'Periods'),),
        (('upper', 'Superior', 'Upper', 'line'), ('mid', 'Meio', 'Middle', 'line'), ('lower', 'Inferior', 'Lower', 'line'))),
    'MAE': (
        'Envelope de média móvel: MM 20 ± 2,5 %',
        'Moving-average envelope: MA 20 ± 2.5 %',
        'Moving-average envelope (Bloomberg MAE): SMA(n) × (1 ± pct/100)',
        'LEAN has no envelope indicator: SMA(n) scaled by 1 ± pct/100',
        (('n', 'Períodos', 'Periods'), ('pct', 'Distância (%)', 'Distance (%)')),
        (('upper', 'Superior', 'Upper', 'line'), ('mid', 'Média', 'Middle', 'line'), ('lower', 'Inferior', 'Lower', 'line'))),
    'SUPERT': (
        'Supertrend 10, 3 × ATR: verde em alta, vermelho em baixa',
        'Supertrend 10, 3 × ATR: green up, red down',
        'Olivier Seban; the usual (TradingView) form: bands (H+L)/2 ± m·Wilder ATR(n), first bar counted as a down trend',
        None,
        (('n', 'Períodos', 'Periods'), ('mult', 'Múltiplo do ATR', 'ATR multiple')),
        (('line', 'Supertrend', 'Supertrend', 'line'), ('up', 'Alta', 'Up', 'none'), ('down', 'Baixa', 'Down', 'none'), ('trend', 'Tendência (+1/−1)', 'Trend (+1/−1)', 'none'))),
    'PSAR': (
        'SAR parabólico de Wilder, passo 0,02 até 0,20',
        "Wilder's parabolic SAR, step 0.02 up to 0.20",
        "Wilder 1978 with TA-Lib's start (direction from the first bar's −DM; the SAR kept outside the two previous bars); a step above the maximum is cut to the maximum, as TA-Lib does",
        None,
        (('step', 'Passo', 'Step'), ('max', 'Máximo', 'Maximum')),
        (('sar', 'SAR', 'SAR', 'dots'), ('trend', 'Tendência (+1/−1)', 'Trend (+1/−1)', 'none'))),
    'KAMA': (
        'Média adaptativa de Kaufman 10 (2 / 30)',
        'Kaufman adaptive moving average 10 (2 / 30)',
        'Kaufman 1995: n-bar efficiency ratio, SC = (ER·(2/3 − 2/31) + 2/31)², seeded with the previous close (TA-Lib). A window with no move at all (0/0, undefined in Kaufman) takes ER 0, the slowest constant; TA-Lib takes ER 1 there, so the two differ after a flat window',
        None,
        (('n', 'Períodos', 'Periods'), ('fast', 'Rápida', 'Fast'), ('slow', 'Lenta', 'Slow')),
        (('kama', 'KAMA', 'KAMA', 'line'),)),
    'PIVOT': (
        'Pivôs clássicos P, R1–R3, S1–S3 do período anterior',
        'Classic pivots P, R1–R3, S1–S3 from the previous period',
        "Floor pivots: P = (H+L+C)/3, R1 = 2P − L, S1 = 2P − H, R2/S2 = P ± (H − L), R3 = H + 2(P − L), S3 = L − 2(H − P). Levels from the previous period (StockCharts' convention): intraday bars under 30 minutes = previous trading day; 30-minute and longer intraday bars = previous week; daily = previous month; weekly and monthly = previous year (a week belongs to the year of its Thursday). The first period in the data is a reference only when the chart says it is complete (intraday data from a session open) or gives the period before it (the previous daily bar)",
        None,
        (),
        (('p', 'Pivô', 'Pivot', 'step'), ('r1', 'R1', 'R1', 'step'), ('r2', 'R2', 'R2', 'step'), ('r3', 'R3', 'R3', 'step'), ('s1', 'S1', 'S1', 'step'), ('s2', 'S2', 'S2', 'step'), ('s3', 'S3', 'S3', 'step'))),
    'FIBPIV': (
        'Pivôs de Fibonacci: P ± 0,382 / 0,618 / 1 × amplitude anterior',
        'Fibonacci pivots: P ± 0.382 / 0.618 / 1 × previous range',
        "P = (H+L+C)/3; R/S = P ± 0.382, 0.618 and 1.000 × (H − L). Levels from the previous period (StockCharts' convention): intraday bars under 30 minutes = previous trading day; 30-minute and longer intraday bars = previous week; daily = previous month; weekly and monthly = previous year (a week belongs to the year of its Thursday). The first period in the data is a reference only when the chart says it is complete (intraday data from a session open) or gives the period before it (the previous daily bar)",
        None,
        (),
        (('p', 'Pivô', 'Pivot', 'step'), ('r1', 'R1', 'R1', 'step'), ('r2', 'R2', 'R2', 'step'), ('r3', 'R3', 'R3', 'step'), ('s1', 'S1', 'S1', 'step'), ('s2', 'S2', 'S2', 'step'), ('s3', 'S3', 'S3', 'step'))),
    'CCI': (
        'Commodity Channel Index 20, níveis ±100',
        'Commodity Channel Index 20, levels ±100',
        'Lambert 1980: (TP − SMA(TP)) / (0.015 × mean absolute deviation around that SMA)',
        'LEAN CommodityChannelIndex: same; a window without deviation gives 0 (here: null) and it has partial values before n bars',
        (('n', 'Períodos', 'Periods'), ('c', 'Constante', 'Constant')),
        (('cci', 'CCI', 'CCI', 'line'),)),
    'WILLR': (
        'Williams %R 14, níveis −20 / −80',
        'Williams %R 14, levels −20 / −80',
        'Larry Williams: −100 × (HH − C)/(HH − LL)',
        'LEAN WilliamsPercentR: same; a window without range gives 0 (here: null)',
        (('n', 'Períodos', 'Periods'),),
        (('wr', '%R', '%R', 'line'),)),
    'MFI': (
        'Índice de fluxo de dinheiro 14, níveis 80 / 20',
        'Money Flow Index 14, levels 80 / 20',
        'Quong & Soudack 1989: flow = TP × volume, positive/negative by the change of TP; 100 × pos/(pos + neg)',
        None,
        (('n', 'Períodos', 'Periods'),),
        (('mfi', 'MFI', 'MFI', 'line'),)),
    'CMF': (
        'Chaikin Money Flow 20',
        'Chaikin Money Flow 20',
        'Chaikin: Σ(multiplier × volume)/Σ volume, multiplier = ((C − L) − (H − C))/(H − L); a bar without range has multiplier 0',
        None,
        (('n', 'Períodos', 'Periods'),),
        (('cmf', 'CMF', 'CMF', 'histogram'),)),
    'AD': (
        'Linha de acumulação/distribuição (Chaikin)',
        'Accumulation/distribution line (Chaikin)',
        'Chaikin: running sum of multiplier × volume',
        'LEAN AccumulationDistribution: same',
        (),
        (('ad', 'A/D', 'A/D', 'line'),)),
    'CHO': (
        'Oscilador de Chaikin: EMA 3 − EMA 10 da linha A/D',
        'Chaikin oscillator: EMA 3 − EMA 10 of the A/D line',
        'Chaikin: EMA(3) − EMA(10) of the A/D line',
        None,
        (('fast', 'Rápida', 'Fast'), ('slow', 'Lenta', 'Slow')),
        (('cho', 'Chaikin', 'Chaikin', 'line'),)),
    'AROON': (
        'Aroon 25: alta e baixa (barras desde a máxima / mínima)',
        'Aroon 25: up and down (bars since the high / low)',
        'Chande 1995: 100 × (n − bars since the n-period high)/n; a window of n + 1 bars; ties go to the most recent bar',
        'LEAN AroonOscillator: same n + 1 bar window and tie rule',
        (('n', 'Períodos', 'Periods'),),
        (('up', 'Aroon alta', 'Aroon up', 'line'), ('down', 'Aroon baixa', 'Aroon down', 'line'))),
    'AROONOSC': (
        'Oscilador Aroon 25 (alta − baixa)',
        'Aroon oscillator 25 (up − down)',
        'Chande 1995: Aroon up − Aroon down',
        'LEAN AroonOscillator: same',
        (('n', 'Períodos', 'Periods'),),
        (('osc', 'Aroon osc.', 'Aroon osc.', 'line'),)),
    'VTX': (
        'Indicador Vortex 14: VI+ e VI−',
        'Vortex indicator 14: VI+ and VI−',
        'Botes & Siepman 2010: Σ|H − previous L| / ΣTR and Σ|L − previous H| / ΣTR',
        None,
        (('n', 'Períodos', 'Periods'),),
        (('plus', 'VI+', 'VI+', 'line'), ('minus', 'VI−', 'VI−', 'line'))),
    'TRIX': (
        'TRIX 15 (variação % da EMA tripla) e sinal 9',
        'TRIX 15 (% change of the triple EMA) and signal 9',
        'Jack Hutson 1983: 1-bar % change of EMA(EMA(EMA(C)))',
        None,
        (('n', 'Períodos', 'Periods'), ('sig', 'Sinal', 'Signal')),
        (('trix', 'TRIX', 'TRIX', 'line'), ('signal', 'Sinal', 'Signal', 'line'))),
    'KST': (
        'Know Sure Thing (Pring) 10/15/20/30, sinal 9',
        'Know Sure Thing (Pring) 10/15/20/30, signal 9',
        'Martin Pring (StockCharts daily form): Σ weight × SMA(ROC), weights 1–4',
        None,
        (('r1', 'ROC 1', 'ROC 1'), ('r2', 'ROC 2', 'ROC 2'), ('r3', 'ROC 3', 'ROC 3'), ('r4', 'ROC 4', 'ROC 4'), ('s1', 'Média 1', 'Average 1'), ('s2', 'Média 2', 'Average 2'), ('s3', 'Média 3', 'Average 3'), ('s4', 'Média 4', 'Average 4'), ('sig', 'Sinal', 'Signal')),
        (('kst', 'KST', 'KST', 'line'), ('signal', 'Sinal', 'Signal', 'line'))),
    'STOCHRSI': (
        'Estocástico do IFR 14/14, %K 3, %D 3 (0–100)',
        'Stochastic RSI 14/14, %K 3, %D 3 (0–100)',
        'Chande & Kroll 1994: (RSI − lowest RSI)/(highest − lowest) over n bars, here × 100 with smoothed %K/%D (k = 1: the original)',
        None,
        (('rsiN', 'Períodos IFR', 'RSI periods'), ('n', 'Períodos', 'Periods'), ('k', '%K', '%K'), ('d', '%D', '%D')),
        (('k', '%K', '%K', 'line'), ('d', '%D', '%D', 'line'))),
    'ROC': (
        'Taxa de variação 12 barras (%)',
        'Rate of change, 12 bars (%)',
        '100 × (C − C[n]) / C[n]',
        'LEAN RateOfChange is a fraction (ROCP is %); a zero base gives 0 in LEAN (here: null)',
        (('n', 'Períodos', 'Periods'),),
        (('roc', 'ROC', 'ROC', 'line'),)),
    'PPO': (
        'Oscilador percentual de preço 12/26/9',
        'Percentage price oscillator 12/26/9',
        'Appel: 100 × (EMA 12 − EMA 26)/EMA 26, signal EMA 9',
        'LEAN PercentagePriceOscillator uses SIMPLE averages by default and has no signal line',
        (('fast', 'Rápida', 'Fast'), ('slow', 'Lenta', 'Slow'), ('sig', 'Sinal', 'Signal')),
        (('hist', 'Histograma', 'Histogram', 'histogram'), ('ppo', 'PPO', 'PPO', 'line'), ('signal', 'Sinal', 'Signal', 'line'))),
}

for _st in STUDIES:
    _pt, _en, _ref, _algo, _params, _outs = _TEXT[_st["id"]]
    _st.update(pt=_pt, en=_en, ref=_ref, algo=_algo,
               output_info=[{"key": k, "pt": a, "en": b, "style": st} for k, a, b, st in _outs])
    for _p, (_k, _a, _b) in zip(_st["params"], _params):
        _p.update(pt=_a, en=_b)

STUDY_BY_ID = {s["id"]: s for s in STUDIES}


def study_params(sid: str, given: dict | None = None) -> dict[str, float]:
    """Defaults of study `sid` overridden by `given`, each clamped to its bounds (rounded when whole), like
    studyParams() of studyregistry.ts; unknown keys are dropped. KeyError for an unknown study."""
    out = {}
    for p in STUDY_BY_ID[sid]["params"]:
        g = (given or {}).get(p["key"])
        v = g if is_num(g) else p["default"]
        if p["int"]:
            v = int(math.floor(v + 0.5))  # Math.round
        out[p["key"]] = min(p["max"], max(p["min"], v))
    return out


# compute() of each studyregistry.ts entry, with the registry's parameter keys mapped to the Python arguments and the
# results under the registry's output keys. (h, lo, c, v, p, keys, prev, first_complete) -> {output: series}.
_RUN = {
    "MA": lambda h, lo, c, v, p, k, pr, fc: {"n1": sma(c, p["n1"]), "n2": sma(c, p["n2"]), "n3": sma(c, p["n3"])},
    "EMA": lambda h, lo, c, v, p, k, pr, fc: {"n1": ema(c, p["n1"]), "n2": ema(c, p["n2"])},
    "BB": lambda h, lo, c, v, p, k, pr, fc: bollinger(c, p["n"], p["k"]),
    "RSI": lambda h, lo, c, v, p, k, pr, fc: {"rsi": rsi(c, p["n"])},
    "MACD": lambda h, lo, c, v, p, k, pr, fc: macd(c, p["fast"], p["slow"], p["signal"]),
    "ATR": lambda h, lo, c, v, p, k, pr, fc: {"atr": atr(h, lo, c, p["n"])},
    "KC": lambda h, lo, c, v, p, k, pr, fc: keltner(h, lo, c, p["n"], p["atrN"], p["k"]),
    "DC": lambda h, lo, c, v, p, k, pr, fc: donchian(h, lo, p["n"]),
    "MAE": lambda h, lo, c, v, p, k, pr, fc: envelope(c, p["n"], p["pct"]),
    "SUPERT": lambda h, lo, c, v, p, k, pr, fc: supertrend(h, lo, c, p["n"], p["mult"]),
    "PSAR": lambda h, lo, c, v, p, k, pr, fc: psar(h, lo, p["step"], p["max"]),
    "KAMA": lambda h, lo, c, v, p, k, pr, fc: {"kama": kama(c, p["n"], p["fast"], p["slow"])},
    "PIVOT": lambda h, lo, c, v, p, k, pr, fc: pivots(h, lo, c, k, False, pr, fc),
    "FIBPIV": lambda h, lo, c, v, p, k, pr, fc: pivots(h, lo, c, k, True, pr, fc),
    "CCI": lambda h, lo, c, v, p, k, pr, fc: {"cci": cci(h, lo, c, p["n"], p["c"])},
    "WILLR": lambda h, lo, c, v, p, k, pr, fc: {"wr": williams_r(h, lo, c, p["n"])},
    "MFI": lambda h, lo, c, v, p, k, pr, fc: {"mfi": mfi(h, lo, c, v, p["n"])},
    "CMF": lambda h, lo, c, v, p, k, pr, fc: {"cmf": cmf(h, lo, c, v, p["n"])},
    "AD": lambda h, lo, c, v, p, k, pr, fc: {"ad": acc_dist(h, lo, c, v)},
    "CHO": lambda h, lo, c, v, p, k, pr, fc: {"cho": chaikin_osc(h, lo, c, v, p["fast"], p["slow"])},
    "AROON": lambda h, lo, c, v, p, k, pr, fc: {x: aroon(h, lo, p["n"])[x] for x in ("up", "down")},
    "AROONOSC": lambda h, lo, c, v, p, k, pr, fc: {"osc": aroon(h, lo, p["n"])["osc"]},
    "VTX": lambda h, lo, c, v, p, k, pr, fc: vortex(h, lo, c, p["n"]),
    "TRIX": lambda h, lo, c, v, p, k, pr, fc: trix(c, p["n"], p["sig"]),
    "KST": lambda h, lo, c, v, p, k, pr, fc: kst(c, p["r1"], p["r2"], p["r3"], p["r4"], p["s1"], p["s2"], p["s3"], p["s4"],
                                                 p["sig"]),
    "STOCHRSI": lambda h, lo, c, v, p, k, pr, fc: stoch_rsi(c, p["rsiN"], p["n"], p["k"], p["d"]),
    "ROC": lambda h, lo, c, v, p, k, pr, fc: {"roc": roc(c, p["n"])},
    "PPO": lambda h, lo, c, v, p, k, pr, fc: ppo(c, p["fast"], p["slow"], p["sig"]),
}


def run_study(sid: str, bars: dict, params: dict | None = None, keys=None, prev: dict | None = None,
              first_complete: bool = False) -> dict[str, Series] | None:
    """runStudy() of studyregistry.ts in the worker: study `sid` on `bars` ({"high", "low", "close"[, "volume"]}, aligned
    lists; a missing "volume" = no volume, so the volume studies give None, never 0) with `params` given by the
    registry's keys (defaults, clamped by study_params) -> {output key: series} with every output of the registry entry.
    keys = each bar's period for the pivots (pivot_keys(); None: every bar its own); prev / first_complete = how the data
    starts for them (PivotStart). None for a study the worker cannot compute (VWAP, ICHI, STOCH, ADX, OBV, VAP, GARCH:
    py is None). KeyError for an unknown id."""
    p = study_params(sid, params)
    run = _RUN.get(sid)
    if run is None:
        return None
    c = list(bars["close"])
    h = list(bars.get("high") or [None] * len(c))
    lo = list(bars.get("low") or [None] * len(c))
    v = bars.get("volume")
    out = run(h, lo, c, None if v is None else list(v), p, keys, prev, first_complete)
    return {k: out[k] for k in STUDY_BY_ID[sid]["outputs"]}


def h_studies(q):
    """GET /api/studies: the chart study registry (public metadata: ids, names, parameters with bounds, outputs,
    warm-up). No market data, nothing read or written."""
    return {"studies": STUDIES, "source": "PersonalBB study registry (studyregistry.ts / techind.py)",
            "assumptions": ["warmup = bars consumed before every non-sparse output has a value, at the default parameters, "
                            "on a series without gaps; null = depends on the calendar (pivots) or on the worker's fit (GARCH)"]}


ROUTES_GET = [(r"^/api/studies$", h_studies)]
