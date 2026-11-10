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

Pure functions, stdlib only.
"""

import math

Num = float | int | None
Series = list[Num]


def is_num(x) -> bool:
    """isNum() of indicators.ts: a finite number (bools are not numbers here)."""
    return x is not None and not isinstance(x, bool) and isinstance(x, (int, float)) and math.isfinite(x)


def sma(v: Series, n: int) -> Series:
    """Simple moving average; None while the window is short or holds a missing value."""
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
    k = 2 / (n + 1)
    return _seeded(v, n, lambda x, prev: x * k + prev * (1 - k))


def wilder(v: Series, n: int) -> Series:
    """Wilder's running average (alpha = 1/n), seeded with the SMA of the first n values."""
    return _seeded(v, n, lambda x, prev: (prev * (n - 1) + x) / n)


def stdev(v: Series, n: int) -> Series:
    """Rolling population standard deviation over n values (the Bollinger convention)."""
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
    mid, sd = sma(v, n), stdev(v, n)
    return {"mid": mid,
            "upper": [None if m is None else m + k * sd[i] for i, m in enumerate(mid)],
            "lower": [None if m is None else m - k * sd[i] for i, m in enumerate(mid)]}


def rsi(v: Series, n: int = 14) -> Series:
    """Wilder's RSI: average gain/loss seeded with the mean of the first n changes, first value at index n. A flat
    window (no loss) gives 100, or 50 when there was no gain either."""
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
    f, s = ema(v, fast), ema(v, slow)
    line = [None if a is None or s[i] is None else a - s[i] for i, a in enumerate(f)]
    signal = ema(line, sig)
    hist = [None if m is None or signal[i] is None else m - signal[i] for i, m in enumerate(line)]
    return {"macd": line, "signal": signal, "hist": hist}


def true_range(high: Series, low: Series, close: Series) -> Series:
    """True range; the first bar (no previous close) is high - low."""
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
    return wilder(true_range(high, low, close), n)


def rolling_max(v: Series, n: int) -> Series:
    """Highest value of the n bars ending at i (bar i included); None while the window is short or holds a missing
    value (highest() of indicators.ts)."""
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
    return shift(sma(volume, n), 1)


def vol_ratio(volume: Series, n: int) -> Series:
    """Volume of bar i / average of the n sessions before it; None without volume or with a zero average."""
    avg = vol_avg_prev(volume, n)
    return [None if not is_num(x) or a is None or a <= 0 else x / a for x, a in zip(volume, avg)]


def vol_zscore(volume: Series, n: int) -> Series:
    """(volume_i - mean of the n sessions before i) / their population sigma; None when sigma is 0 (no variation)."""
    avg, sd = vol_avg_prev(volume, n), shift(stdev(volume, n), 1)
    return [None if not is_num(x) or a is None or s is None or s == 0 else (x - a) / s
            for x, a, s in zip(volume, avg, sd)]
