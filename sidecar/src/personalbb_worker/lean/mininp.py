"""`np` for strategy files: a stdlib stand-in for the handful of numpy calls LEAN examples make (np.pi, np.mean,
np.std, np.log, np.sqrt, np.array arithmetic, np.isnan …). The worker ships no numpy; a strategy that needs more
fails with AttributeError naming the function (and is catalogued as not runnable). Semantics follow numpy where
implemented: std/var default ddof=0, functions apply element-wise to lists / arrays.
"""

import math
import random as _random
import statistics

pi = math.pi
e = math.e
nan = float("nan")
NaN = nan
inf = float("inf")
Inf = inf
newaxis = None
float64 = float
float32 = float
int64 = int
int32 = int
bool_ = bool


def _seq(x):
    if isinstance(x, (list, tuple, ndarray)):
        return list(x)
    vals = getattr(x, "values", None)
    if isinstance(vals, list):
        return list(vals)
    if hasattr(x, "__iter__") and not isinstance(x, (str, bytes, dict)):
        return list(x)
    return None


def _flat(x):
    s = _seq(x)
    if s is None:
        return [x]
    out = []
    for v in s:
        sub = _seq(v)
        out.extend(_flat(v) if sub is not None else [v])
    return out


class ndarray(list):
    """A list with element-wise arithmetic (1-D; nested lists for 2-D)."""

    @property
    def shape(self):
        if self and isinstance(self[0], (list, tuple)):
            return (len(self), len(self[0]))
        return (len(self),)

    @property
    def size(self):
        return len(_flat(self))

    @property
    def T(self):
        if self and isinstance(self[0], (list, tuple)):
            return ndarray(ndarray(r) for r in zip(*self))
        return self

    def _bin(self, o, f):
        os_ = _seq(o)
        if os_ is not None:
            return ndarray(f(a, b) for a, b in zip(self, os_))
        return ndarray(f(a, o) for a in self)

    def __add__(self, o):
        return self._bin(o, lambda a, b: a + b)

    __radd__ = __add__

    def __sub__(self, o):
        return self._bin(o, lambda a, b: a - b)

    def __rsub__(self, o):
        return self._bin(o, lambda a, b: b - a)

    def __mul__(self, o):
        return self._bin(o, lambda a, b: a * b)

    __rmul__ = __mul__

    def __truediv__(self, o):
        return self._bin(o, lambda a, b: a / b)

    def __rtruediv__(self, o):
        return self._bin(o, lambda a, b: b / a)

    def __pow__(self, o):
        return self._bin(o, lambda a, b: a ** b)

    def __neg__(self):
        return ndarray(-a for a in self)

    def __gt__(self, o):
        return self._bin(o, lambda a, b: a > b)

    def __lt__(self, o):
        return self._bin(o, lambda a, b: a < b)

    def __getitem__(self, k):
        if isinstance(k, (list, ndarray)) and k and isinstance(k[0], bool):
            return ndarray(v for v, m in zip(self, k) if m)
        r = list.__getitem__(self, k)
        return ndarray(r) if isinstance(k, slice) else r

    def mean(self, axis=None):
        return mean(self, axis)

    def std(self, axis=None, ddof=0):
        return std(self, axis, ddof)

    def sum(self, axis=None):
        return sum_(self, axis)

    def max(self):
        return max(_flat(self))

    def min(self):
        return min(_flat(self))

    def tolist(self):
        return list(self)

    def reshape(self, *shape):
        return self

    def flatten(self):
        return ndarray(_flat(self))

    def dot(self, o):
        return dot(self, o)


def array(x, dtype=None, *a, **k):
    s = _seq(x)
    if s is None:
        return ndarray([x])
    return ndarray(array(v) if _seq(v) is not None else v for v in s)


asarray = array


def _elementwise(f):
    def g(x, *a, **k):
        s = _seq(x)
        if s is None:
            return f(x, *a, **k)
        return ndarray(g(v, *a, **k) for v in s)
    g.__name__ = f.__name__
    return g


sqrt = _elementwise(math.sqrt)
log = _elementwise(math.log)
log10 = _elementwise(math.log10)
log1p = _elementwise(math.log1p)
log2 = _elementwise(math.log2)
exp = _elementwise(math.exp)
expm1 = _elementwise(math.expm1)
floor = _elementwise(math.floor)
ceil = _elementwise(math.ceil)
sin = _elementwise(math.sin)
cos = _elementwise(math.cos)
tanh = _elementwise(math.tanh)
absolute = _elementwise(abs)
abs = absolute
isnan = _elementwise(lambda v: isinstance(v, float) and math.isnan(v))
isinf = _elementwise(lambda v: isinstance(v, float) and math.isinf(v))
isfinite = _elementwise(lambda v: not (isinstance(v, float) and (math.isnan(v) or math.isinf(v))))
sign = _elementwise(lambda v: (v > 0) - (v < 0))


def round(x, decimals=0):  # noqa: A001 - numpy name
    s = _seq(x)
    if s is None:
        return __builtins__["round"](x, decimals) if isinstance(__builtins__, dict) else __import__("builtins").round(x, decimals)
    return ndarray(round(v, decimals) for v in s)


around = round


def power(a, b):
    return _elementwise(lambda v: v ** b)(a)


def square(a):
    return _elementwise(lambda v: v * v)(a)


def _axis(x, axis, f):
    s = _seq(x)
    if axis is None or s is None or not s or _seq(s[0]) is None:
        return f(_flat(x))
    rows = [_seq(r) for r in s]
    if axis == 0:
        return ndarray(f(list(col)) for col in zip(*rows))
    return ndarray(f(r) for r in rows)


def _clean(v):
    return [x for x in v if x is not None]


def mean(x, axis=None, *a, **k):
    return _axis(x, axis, lambda v: sum(v) / len(v) if v else nan)


average = mean


def nanmean(x, axis=None):
    return _axis(x, axis, lambda v: (lambda w: sum(w) / len(w) if w else nan)([t for t in v if not (isinstance(t, float) and math.isnan(t))]))


def median(x, axis=None):
    return _axis(x, axis, lambda v: statistics.median(v) if v else nan)


def var(x, axis=None, ddof=0, *a, **k):
    def f(v):
        n = len(v)
        if n - ddof <= 0:
            return nan
        m = sum(v) / n
        return sum((t - m) ** 2 for t in v) / (n - ddof)
    return _axis(x, axis, f)


def std(x, axis=None, ddof=0, *a, **k):
    v = var(x, axis, ddof)
    return sqrt(v) if not (isinstance(v, float) and math.isnan(v)) else v


def sum_(x, axis=None, *a, **k):
    return _axis(x, axis, lambda v: __import__("builtins").sum(v))


def prod(x, axis=None):
    return _axis(x, axis, math.prod)


def amax(x, axis=None):
    return _axis(x, axis, lambda v: __import__("builtins").max(v))


def amin(x, axis=None):
    return _axis(x, axis, lambda v: __import__("builtins").min(v))


def maximum(a, b):
    sa, sb = _seq(a), _seq(b)
    if sa is None and sb is None:
        return a if a >= b else b
    sa = sa if sa is not None else [a] * len(sb)
    sb = sb if sb is not None else [b] * len(sa)
    return ndarray(x if x >= y else y for x, y in zip(sa, sb))


def minimum(a, b):
    sa, sb = _seq(a), _seq(b)
    if sa is None and sb is None:
        return a if a <= b else b
    sa = sa if sa is not None else [a] * len(sb)
    sb = sb if sb is not None else [b] * len(sa)
    return ndarray(x if x <= y else y for x, y in zip(sa, sb))


def argmax(x):
    v = _flat(x)
    return v.index(__import__("builtins").max(v))


def argmin(x):
    v = _flat(x)
    return v.index(__import__("builtins").min(v))


def argsort(x):
    v = _flat(x)
    return ndarray(sorted(range(len(v)), key=lambda i: v[i]))


def cumsum(x):
    acc, out = 0.0, ndarray()
    for v in _flat(x):
        acc += v
        out.append(acc)
    return out


def cumprod(x):
    acc, out = 1.0, ndarray()
    for v in _flat(x):
        acc *= v
        out.append(acc)
    return out


def diff(x, n=1):
    v = _flat(x)
    for _ in range(n):
        v = [b - a for a, b in zip(v, v[1:])]
    return ndarray(v)


def zeros(shape, *a, **k):
    if isinstance(shape, tuple):
        return ndarray(ndarray([0.0] * shape[1]) for _ in range(shape[0])) if len(shape) == 2 else ndarray([0.0] * shape[0])
    return ndarray([0.0] * int(shape))


def ones(shape, *a, **k):
    if isinstance(shape, tuple):
        return ndarray(ndarray([1.0] * shape[1]) for _ in range(shape[0])) if len(shape) == 2 else ndarray([1.0] * shape[0])
    return ndarray([1.0] * int(shape))


def full(shape, value, *a, **k):
    return ndarray([value] * int(shape if not isinstance(shape, tuple) else shape[0]))


def arange(start, stop=None, step=1):
    if stop is None:
        start, stop = 0, start
    out, v = ndarray(), start
    while (step > 0 and v < stop) or (step < 0 and v > stop):
        out.append(v)
        v += step
    return out


def linspace(start, stop, num=50):
    if num == 1:
        return ndarray([start])
    return ndarray(start + (stop - start) * i / (num - 1) for i in range(num))


def dot(a, b):
    sa, sb = _seq(a), _seq(b)
    if sa is None or sb is None:
        return a * b
    if sa and _seq(sa[0]) is not None:
        return ndarray(dot(r, b) for r in sa)
    return __import__("builtins").sum(x * y for x, y in zip(sa, sb))


def where(cond, x=None, y=None):
    c = _flat(cond)
    if x is None:
        return (ndarray(i for i, v in enumerate(c) if v),)
    xs = _seq(x) or [x] * len(c)
    ys = _seq(y) or [y] * len(c)
    return ndarray(a if m else b for m, a, b in zip(c, xs, ys))


def percentile(x, q, *a, **k):
    v = sorted(_flat(x))
    if not v:
        return nan
    kk = (len(v) - 1) * q / 100
    lo, hi = math.floor(kk), math.ceil(kk)
    return v[lo] + (v[hi] - v[lo]) * (kk - lo)


def quantile(x, q):
    return percentile(x, q * 100)


def corrcoef(a, b=None):
    rows = [_flat(r) for r in (_seq(a) if b is None else [a, b])]
    n = len(rows)
    out = []
    for i in range(n):
        row = []
        for j in range(n):
            x, y = rows[i], rows[j]
            mx, my = sum_(x) / len(x), sum_(y) / len(y)
            sx = math.sqrt(sum_([(t - mx) ** 2 for t in x]))
            sy = math.sqrt(sum_([(t - my) ** 2 for t in y]))
            row.append(sum_([(p - mx) * (q - my) for p, q in zip(x, y)]) / (sx * sy) if sx and sy else nan)
        out.append(ndarray(row))
    return ndarray(out)


def cov(a, b=None, ddof=1):
    rows = [_flat(r) for r in (_seq(a) if b is None else [a, b])]
    n = len(rows)
    out = []
    for i in range(n):
        row = []
        for j in range(n):
            x, y = rows[i], rows[j]
            mx, my = sum_(x) / len(x), sum_(y) / len(y)
            row.append(sum_([(p - mx) * (q - my) for p, q in zip(x, y)]) / (len(x) - ddof))
        out.append(ndarray(row))
    return ndarray(out)


def polyfit(x, y, deg=1):
    if deg != 1:
        raise NotImplementedError("np.polyfit: only degree 1 in PersonalBB's numpy stand-in")
    xs, ys = _flat(x), _flat(y)
    mx, my = sum_(xs) / len(xs), sum_(ys) / len(ys)
    sxx = sum_([(t - mx) ** 2 for t in xs])
    b = sum_([(p - mx) * (q - my) for p, q in zip(xs, ys)]) / sxx if sxx else 0.0
    return ndarray([b, my - b * mx])


def clip(x, lo, hi):
    return _elementwise(lambda v: lo if v < lo else hi if v > hi else v)(x)


def isclose(a, b, rtol=1e-05, atol=1e-08):
    return __import__("builtins").abs(a - b) <= atol + rtol * __import__("builtins").abs(b)


def allclose(a, b, rtol=1e-05, atol=1e-08):
    return all(isclose(x, y, rtol, atol) for x, y in zip(_flat(a), _flat(b)))


def concatenate(arrs, *a, **k):
    out = ndarray()
    for x in arrs:
        out.extend(_seq(x) or [x])
    return out


def append(arr, values):
    return concatenate([arr, _seq(values) or [values]])


def unique(x):
    return ndarray(sorted(set(_flat(x))))


def count_nonzero(x):
    return __import__("builtins").sum(1 for v in _flat(x) if v)


def nan_to_num(x, nan=0.0):
    return _elementwise(lambda v: nan if isinstance(v, float) and math.isnan(v) else v)(x)


class _Random:
    def __init__(self):
        self._r = _random.Random()

    def seed(self, s=None):
        self._r.seed(s)

    def random(self, size=None):
        return self._r.random() if size is None else ndarray(self._r.random() for _ in range(int(size)))

    rand = random

    def randn(self, size=None):
        return self._r.gauss(0, 1) if size is None else ndarray(self._r.gauss(0, 1) for _ in range(int(size)))

    def normal(self, loc=0.0, scale=1.0, size=None):
        return self._r.gauss(loc, scale) if size is None else ndarray(self._r.gauss(loc, scale) for _ in range(int(size)))

    def randint(self, low, high=None, size=None):
        if high is None:
            low, high = 0, low
        return self._r.randrange(low, high) if size is None else ndarray(self._r.randrange(low, high) for _ in range(int(size)))

    def choice(self, seq, size=None, replace=True):
        s = _seq(seq) if _seq(seq) is not None else list(range(int(seq)))
        if size is None:
            return self._r.choice(s)
        return ndarray(self._r.choices(s, k=int(size)) if replace else self._r.sample(s, int(size)))

    def uniform(self, low=0.0, high=1.0, size=None):
        return self._r.uniform(low, high) if size is None else ndarray(self._r.uniform(low, high) for _ in range(int(size)))

    def shuffle(self, x):
        self._r.shuffle(x)


random = _Random()


def __getattr__(name):
    raise AttributeError(f"np.{name} is not available in PersonalBB's numpy stand-in (no numpy in the worker)")


# numpy's name for sum (sum_ avoids shadowing the builtin inside this module)
globals()["sum"] = sum_
globals()["max"] = amax
globals()["min"] = amin
