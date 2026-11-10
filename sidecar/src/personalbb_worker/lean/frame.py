"""A small pandas look-alike for history() results (the worker has no pandas).

LEAN returns history as a DataFrame indexed by (symbol, time) with open/high/low/close/volume columns. Frame covers
the operations algorithms use on it: frame["close"] / frame.close, frame.loc[symbol] (time-indexed frame),
frame["close"].unstack(level=0) (time × symbol), .iloc, .empty, len, .tail / .head, .values, .index, .columns,
.pct_change(), .dropna(), .mean() / .std() / .sum() / .min() / .max(), .iterrows(), .to_dict(), .shape. Series
supports element-wise arithmetic and comparisons, rolling(n).mean(), shift, diff, cumsum, cumprod, apply, tolist.
std() uses ddof=1 as pandas. Anything else raises AttributeError naming the pandas method.
"""

import math
from datetime import datetime


def _isnan(x) -> bool:
    return x is None or (isinstance(x, float) and math.isnan(x))


def _mean(xs):
    v = [x for x in xs if not _isnan(x)]
    return sum(v) / len(v) if v else float("nan")


def _std(xs, ddof=1):
    v = [x for x in xs if not _isnan(x)]
    if len(v) <= ddof:
        return float("nan")
    m = sum(v) / len(v)
    return math.sqrt(sum((x - m) ** 2 for x in v) / (len(v) - ddof))


class _ILoc:
    def __init__(self, obj):
        self.o = obj

    def __getitem__(self, i):
        return self.o._iloc(i)


class _Loc:
    def __init__(self, obj):
        self.o = obj

    def __getitem__(self, k):
        return self.o._loc(k)


class Index(list):
    """A list of labels; for (symbol, time) tuples, .levels / get_level_values as pandas' MultiIndex."""

    @property
    def levels(self):
        if self and isinstance(self[0], tuple):
            return [Index(sorted(set(t[i] for t in self), key=str)) for i in range(len(self[0]))]
        return [Index(self)]

    def get_level_values(self, level):
        return Index(t[level] if isinstance(t, tuple) else t for t in self)

    def unique(self):
        return Index(dict.fromkeys(self))

    def tolist(self):
        return list(self)

    @property
    def values(self):
        return list(self)

    def __getattr__(self, name):
        if name in ("date", "year", "month", "day"):
            return Index(getattr(x, name)() if name == "date" else getattr(x, name) for x in self)
        raise AttributeError(f"Index.{name} is not available in PersonalBB's pandas-lite")


class Series:
    def __init__(self, values=None, index=None, name=None):
        if isinstance(values, dict):
            index, values = list(values.keys()), list(values.values())
        self.values = list(values or [])
        self.index = Index(index if index is not None else range(len(self.values)))
        self.name = name

    # ---- access
    def __len__(self):
        return len(self.values)

    def __iter__(self):
        return iter(self.values)

    def __getitem__(self, k):
        if isinstance(k, slice):
            return Series(self.values[k], self.index[k], self.name)
        if isinstance(k, Series):  # boolean mask
            return Series([v for v, m in zip(self.values, k.values) if m], [i for i, m in zip(self.index, k.values) if m], self.name)
        if isinstance(k, int) and k not in self.index:
            return self.values[k]
        return self._loc(k)

    def _iloc(self, i):
        if isinstance(i, slice):
            return Series(self.values[i], self.index[i], self.name)
        if isinstance(i, list):
            return Series([self.values[j] for j in i], [self.index[j] for j in i], self.name)
        return self.values[i]

    def _loc(self, k):
        if isinstance(k, slice):
            lo, hi = k.start, k.stop
            pairs = [(i, v) for i, v in zip(self.index, self.values) if (lo is None or _ge(i, lo)) and (hi is None or _le(i, hi))]
            return Series([v for _, v in pairs], [i for i, _ in pairs], self.name)
        hits = [v for i, v in zip(self.index, self.values) if i == k or (isinstance(i, tuple) and i[0] == k)]
        sub = [(i[1:] if len(i) > 2 else i[1], v) for i, v in zip(self.index, self.values) if isinstance(i, tuple) and i[0] == k]
        if sub:
            return Series([v for _, v in sub], [i for i, _ in sub], self.name)
        if len(hits) == 1:
            return hits[0]
        if not hits:
            raise KeyError(k)
        return Series(hits, None, self.name)

    @property
    def iloc(self):
        return _ILoc(self)

    @property
    def loc(self):
        return _Loc(self)

    @property
    def empty(self):
        return not self.values

    @property
    def shape(self):
        return (len(self.values),)

    @property
    def size(self):
        return len(self.values)

    def tolist(self):
        return list(self.values)

    to_list = tolist

    def to_dict(self):
        return dict(zip(self.index, self.values))

    def items(self):
        return zip(self.index, self.values)

    iteritems = items

    def keys(self):
        return self.index

    def copy(self):
        return Series(self.values, self.index, self.name)

    def head(self, n=5):
        return self._iloc(slice(0, n))

    def tail(self, n=5):
        return self._iloc(slice(max(0, len(self.values) - n), None))

    # ---- reductions
    def mean(self, *a, **k):
        return _mean(self.values)

    def std(self, ddof=1, *a, **k):
        return _std(self.values, ddof)

    def var(self, ddof=1, *a, **k):
        s = _std(self.values, ddof)
        return s * s

    def sum(self, *a, **k):
        return sum(v for v in self.values if not _isnan(v))

    def min(self, *a, **k):
        return min(v for v in self.values if not _isnan(v))

    def max(self, *a, **k):
        return max(v for v in self.values if not _isnan(v))

    def median(self, *a, **k):
        v = sorted(x for x in self.values if not _isnan(x))
        n = len(v)
        return float("nan") if not n else v[n // 2] if n % 2 else (v[n // 2 - 1] + v[n // 2]) / 2

    def count(self):
        return sum(1 for v in self.values if not _isnan(v))

    def idxmax(self):
        return self.index[max(range(len(self.values)), key=lambda i: self.values[i])]

    def idxmin(self):
        return self.index[min(range(len(self.values)), key=lambda i: self.values[i])]

    def prod(self):
        p = 1.0
        for v in self.values:
            if not _isnan(v):
                p *= v
        return p

    def quantile(self, q=0.5):
        v = sorted(x for x in self.values if not _isnan(x))
        if not v:
            return float("nan")
        k = (len(v) - 1) * q
        lo, hi = math.floor(k), math.ceil(k)
        return v[lo] + (v[hi] - v[lo]) * (k - lo)

    def corr(self, other):
        pairs = [(a, b) for a, b in zip(self.values, other.values) if not _isnan(a) and not _isnan(b)]
        if len(pairs) < 2:
            return float("nan")
        ma, mb = _mean([p[0] for p in pairs]), _mean([p[1] for p in pairs])
        sa = math.sqrt(sum((a - ma) ** 2 for a, _ in pairs))
        sb = math.sqrt(sum((b - mb) ** 2 for _, b in pairs))
        return sum((a - ma) * (b - mb) for a, b in pairs) / (sa * sb) if sa and sb else float("nan")

    def cov(self, other):
        pairs = [(a, b) for a, b in zip(self.values, other.values) if not _isnan(a) and not _isnan(b)]
        if len(pairs) < 2:
            return float("nan")
        ma, mb = _mean([p[0] for p in pairs]), _mean([p[1] for p in pairs])
        return sum((a - ma) * (b - mb) for a, b in pairs) / (len(pairs) - 1)

    # ---- transforms
    def _map(self, f):
        return Series([None if _isnan(v) else f(v) for v in self.values], self.index, self.name)

    def apply(self, f, *a, **k):
        return Series([f(v) for v in self.values], self.index, self.name)

    def abs(self):
        return self._map(abs)

    def pct_change(self, periods=1, *a, **k):
        v = self.values
        return Series([float("nan") if i < periods or _isnan(v[i]) or _isnan(v[i - periods]) or not v[i - periods]
                       else v[i] / v[i - periods] - 1 for i in range(len(v))], self.index, self.name)

    def diff(self, periods=1):
        v = self.values
        return Series([float("nan") if i < periods or _isnan(v[i]) or _isnan(v[i - periods]) else v[i] - v[i - periods]
                       for i in range(len(v))], self.index, self.name)

    def shift(self, periods=1):
        v = self.values
        n = len(v)
        out = [float("nan")] * n
        for i in range(n):
            j = i - periods
            if 0 <= j < n:
                out[i] = v[j]
        return Series(out, self.index, self.name)

    def dropna(self, *a, **k):
        keep = [(i, v) for i, v in zip(self.index, self.values) if not _isnan(v)]
        return Series([v for _, v in keep], [i for i, _ in keep], self.name)

    def fillna(self, value=0.0, *a, **k):
        return Series([value if _isnan(v) else v for v in self.values], self.index, self.name)

    def cumsum(self):
        acc, out = 0.0, []
        for v in self.values:
            acc += 0.0 if _isnan(v) else v
            out.append(acc)
        return Series(out, self.index, self.name)

    def cumprod(self):
        acc, out = 1.0, []
        for v in self.values:
            acc *= 1.0 if _isnan(v) else v
            out.append(acc)
        return Series(out, self.index, self.name)

    def rolling(self, window, *a, **k):
        return _Rolling(self, int(window))

    def ewm(self, span=None, com=None, alpha=None, *a, **k):
        if alpha is None:
            alpha = 2 / (span + 1) if span else 1 / (1 + com)
        return _Ewm(self, alpha)

    def unstack(self, level=0):
        """(symbol, time)-indexed series -> Frame indexed by time with one column per symbol."""
        cols: dict = {}
        times: dict = {}
        for (s, t), v in zip(self.index, self.values):
            cols.setdefault(s, {})[t] = v
            times[t] = None
        ts = sorted(times)
        return Frame({str(s): [d.get(t, float("nan")) for t in ts] for s, d in cols.items()}, ts)

    def sort_values(self, ascending=True, *a, **k):
        pairs = sorted(zip(self.index, self.values), key=lambda p: p[1], reverse=not ascending)
        return Series([v for _, v in pairs], [i for i, _ in pairs], self.name)

    def sort_index(self, ascending=True, *a, **k):
        pairs = sorted(zip(self.index, self.values), key=lambda p: p[0], reverse=not ascending)
        return Series([v for _, v in pairs], [i for i, _ in pairs], self.name)

    def nlargest(self, n=5):
        return self.sort_values(False).head(n)

    def nsmallest(self, n=5):
        return self.sort_values(True).head(n)

    def droplevel(self, level=0):
        return Series(self.values, [i[1] if isinstance(i, tuple) else i for i in self.index], self.name)

    def resample(self, rule, *a, **k):
        raise AttributeError("Series.resample is not available in PersonalBB's pandas-lite")

    def __array__(self):
        return self.values

    # ---- arithmetic
    def _bin(self, o, f):
        if isinstance(o, Series):
            return Series([None if _isnan(a) or _isnan(b) else f(a, b) for a, b in zip(self.values, o.values)], self.index, self.name)
        return self._map(lambda a: f(a, o))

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
        return self._bin(o, lambda a, b: a / b if b else float("nan"))

    def __rtruediv__(self, o):
        return self._bin(o, lambda a, b: b / a if a else float("nan"))

    def __pow__(self, o):
        return self._bin(o, lambda a, b: a ** b)

    def __neg__(self):
        return self._map(lambda a: -a)

    def __gt__(self, o):
        return self._bin(o, lambda a, b: a > b)

    def __lt__(self, o):
        return self._bin(o, lambda a, b: a < b)

    def __ge__(self, o):
        return self._bin(o, lambda a, b: a >= b)

    def __le__(self, o):
        return self._bin(o, lambda a, b: a <= b)

    def __float__(self):
        if len(self.values) == 1:
            return float(self.values[0])
        raise TypeError("only a one-element Series converts to float")

    def __repr__(self):
        rows = [f"{i}    {v}" for i, v in list(zip(self.index, self.values))[-10:]]
        return "\n".join(rows) + f"\nName: {self.name}, Length: {len(self.values)}"

    def __getattr__(self, name):
        if name.startswith("_"):
            raise AttributeError(name)
        raise AttributeError(f"Series.{name} is not available in PersonalBB's pandas-lite (no pandas in the worker)")


def _ge(a, b):
    try:
        return a >= b
    except TypeError:
        return str(a) >= str(b)


def _le(a, b):
    try:
        return a <= b
    except TypeError:
        return str(a) <= str(b)


class _Rolling:
    def __init__(self, s: Series, n: int):
        self.s, self.n = s, n

    def _apply(self, f):
        v = self.s.values
        out = [float("nan") if i + 1 < self.n else f(v[i + 1 - self.n:i + 1]) for i in range(len(v))]
        return Series(out, self.s.index, self.s.name)

    def mean(self):
        return self._apply(_mean)

    def std(self, ddof=1):
        return self._apply(lambda w: _std(w, ddof))

    def sum(self):
        return self._apply(lambda w: sum(w))

    def max(self):
        return self._apply(max)

    def min(self):
        return self._apply(min)

    def apply(self, f, *a, **k):
        return self._apply(f)


class _Ewm:
    def __init__(self, s: Series, alpha: float):
        self.s, self.a = s, alpha

    def mean(self):
        out, m = [], None
        for v in self.s.values:
            if not _isnan(v):
                m = v if m is None else self.a * v + (1 - self.a) * m
            out.append(m if m is not None else float("nan"))
        return Series(out, self.s.index, self.s.name)


class Frame:
    """Columns of equal length over one index (tuples (symbol, time) for history results)."""

    def __init__(self, columns: dict | None = None, index=None):
        columns = columns or {}
        n = len(next(iter(columns.values()))) if columns else 0
        self._cols = {k: list(v) for k, v in columns.items()}
        self.index = Index(index if index is not None else range(n))

    @property
    def columns(self):
        return Index(self._cols.keys())

    @property
    def empty(self):
        return len(self.index) == 0

    @property
    def shape(self):
        return (len(self.index), len(self._cols))

    def __len__(self):
        return len(self.index)

    def __contains__(self, k):
        return k in self._cols

    def __iter__(self):
        return iter(self._cols)

    def __getitem__(self, k):
        if isinstance(k, str) and k in self._cols:
            return Series(self._cols[k], self.index, k)
        if isinstance(k, str) and k.lower() in self._cols:
            return Series(self._cols[k.lower()], self.index, k.lower())
        if isinstance(k, list):
            return Frame({c: self._cols[c] for c in k}, self.index)
        if isinstance(k, Series):  # boolean mask
            keep = [i for i, m in enumerate(k.values) if m]
            return self._rows(keep)
        if isinstance(k, slice):
            return self._iloc(k)
        hit = self._sym(k)
        if hit is not None:
            return hit
        raise KeyError(k)

    def __setitem__(self, k, v):
        self._cols[k] = list(v.values if isinstance(v, Series) else v if isinstance(v, list) else [v] * len(self.index))

    def __getattr__(self, name):
        if name.startswith("_"):
            raise AttributeError(name)
        cols = self.__dict__.get("_cols", {})
        if name in cols:
            return Series(cols[name], self.index, name)
        if name.lower() in cols:
            return Series(cols[name.lower()], self.index, name.lower())
        raise AttributeError(f"DataFrame.{name} is not available in PersonalBB's pandas-lite (no pandas in the worker)")

    def _rows(self, keep):
        return Frame({c: [v[i] for i in keep] for c, v in self._cols.items()}, [self.index[i] for i in keep])

    def _sym(self, k):
        """Rows whose first index level equals k (a symbol): a time-indexed frame, or None."""
        keep = [i for i, t in enumerate(self.index) if isinstance(t, tuple) and t[0] == k]
        if not keep:
            return None
        return Frame({c: [v[i] for i in keep] for c, v in self._cols.items()}, [self.index[i][1] for i in keep])

    def _iloc(self, i):
        if isinstance(i, tuple):
            r, c = i
            row = self._iloc(r)
            cols = list(self._cols)
            if isinstance(row, Series):
                return row.values[c] if isinstance(c, int) else row[cols[c] if isinstance(c, int) else c]
            return Frame({cols[j]: row._cols[cols[j]] for j in (range(len(cols))[c] if isinstance(c, slice) else [c])}, row.index)
        if isinstance(i, slice):
            idx = list(range(len(self.index)))[i]
            return self._rows(idx)
        if isinstance(i, list):
            return self._rows(i)
        n = len(self.index)
        j = i + n if i < 0 else i
        if not 0 <= j < n:
            raise IndexError(i)
        return Series([v[j] for v in self._cols.values()], list(self._cols), self.index[j])

    def _loc(self, k):
        if isinstance(k, tuple) and len(k) == 2 and not (self.index and isinstance(self.index[0], tuple) and len(self.index[0]) == 2
                                                           and k in self.index):
            rows, col = k
            sub = self._loc(rows)
            return sub[col] if isinstance(sub, Frame) else sub[col]
        if isinstance(k, slice):
            lo, hi = k.start, k.stop
            keep = [i for i, t in enumerate(self.index) if (lo is None or _ge(t, lo)) and (hi is None or _le(t, hi))]
            return self._rows(keep)
        hit = self._sym(k)
        if hit is not None:
            return hit
        if k in self.index:
            j = self.index.index(k)
            return Series([v[j] for v in self._cols.values()], list(self._cols), k)
        raise KeyError(k)

    @property
    def iloc(self):
        return _ILoc(self)

    @property
    def loc(self):
        return _Loc(self)

    @property
    def values(self):
        return [[v[i] for v in self._cols.values()] for i in range(len(self.index))]

    def head(self, n=5):
        return self._iloc(slice(0, n))

    def tail(self, n=5):
        return self._iloc(slice(max(0, len(self.index) - n), None))

    def copy(self):
        return Frame(self._cols, self.index)

    def iterrows(self):
        for i in range(len(self.index)):
            yield self.index[i], self._iloc(i)

    def itertuples(self, index=True):
        from collections import namedtuple
        Row = namedtuple("Row", (["Index"] if index else []) + [c if c.isidentifier() else f"c{j}" for j, c in enumerate(self._cols)])
        for i in range(len(self.index)):
            vals = [v[i] for v in self._cols.values()]
            yield Row(*(([self.index[i]] if index else []) + vals))

    def items(self):
        for c in self._cols:
            yield c, self[c]

    def to_dict(self, orient="dict"):
        if orient == "list":
            return {c: list(v) for c, v in self._cols.items()}
        return {c: dict(zip(self.index, v)) for c, v in self._cols.items()}

    def _colmap(self, f):
        return Frame({c: f(Series(v, self.index, c)).values for c, v in self._cols.items()}, self.index)

    def pct_change(self, periods=1, *a, **k):
        return self._colmap(lambda s: s.pct_change(periods))

    def diff(self, periods=1):
        return self._colmap(lambda s: s.diff(periods))

    def shift(self, periods=1):
        return self._colmap(lambda s: s.shift(periods))

    def fillna(self, value=0.0, *a, **k):
        return self._colmap(lambda s: s.fillna(value))

    def dropna(self, *a, **k):
        keep = [i for i in range(len(self.index)) if not any(_isnan(v[i]) for v in self._cols.values())]
        return self._rows(keep)

    def _reduce(self, f, axis=0):
        if axis in (1, "columns"):
            return Series([f([v[i] for v in self._cols.values()]) for i in range(len(self.index))], self.index)
        return Series([f(Series(v)) for v in self._cols.values()], list(self._cols))

    def mean(self, axis=0, *a, **k):
        return self._reduce(lambda s: s.mean() if isinstance(s, Series) else _mean(s), axis)

    def std(self, axis=0, ddof=1, *a, **k):
        return self._reduce(lambda s: s.std(ddof) if isinstance(s, Series) else _std(s, ddof), axis)

    def sum(self, axis=0, *a, **k):
        return self._reduce(lambda s: s.sum() if isinstance(s, Series) else sum(x for x in s if not _isnan(x)), axis)

    def min(self, axis=0, *a, **k):
        return self._reduce(lambda s: s.min() if isinstance(s, Series) else min(s), axis)

    def max(self, axis=0, *a, **k):
        return self._reduce(lambda s: s.max() if isinstance(s, Series) else max(s), axis)

    def cov(self):
        cols = list(self._cols)
        return Frame({a: [Series(self._cols[a]).cov(Series(self._cols[b])) for b in cols] for a in cols}, cols)

    def corr(self):
        cols = list(self._cols)
        return Frame({a: [Series(self._cols[a]).corr(Series(self._cols[b])) for b in cols] for a in cols}, cols)

    def unstack(self, level=0):
        if len(self._cols) == 1:
            c = next(iter(self._cols))
            return self[c].unstack(level)
        raise AttributeError("DataFrame.unstack of several columns: select one column first (history['close'].unstack(level=0))")

    def droplevel(self, level=0):
        return Frame(self._cols, [i[1] if isinstance(i, tuple) else i for i in self.index])

    def rolling(self, window, *a, **k):
        return _FrameRolling(self, int(window))

    def apply(self, f, axis=0, *a, **k):
        if axis in (1, "columns"):
            return Series([f(self._iloc(i)) for i in range(len(self.index))], self.index)
        return Series([f(Series(v, self.index, c)) for c, v in self._cols.items()], list(self._cols))

    def __repr__(self):
        cols = list(self._cols)
        lines = ["\t".join(["index"] + cols)]
        for i in range(max(0, len(self.index) - 10), len(self.index)):
            lines.append("\t".join([str(self.index[i])] + [f"{self._cols[c][i]}" for c in cols]))
        return "\n".join(lines) + f"\n[{len(self.index)} rows x {len(cols)} columns]"


class _FrameRolling:
    def __init__(self, f: Frame, n: int):
        self.f, self.n = f, n

    def _m(self, name):
        return Frame({c: getattr(Series(v, self.f.index, c).rolling(self.n), name)().values for c, v in self.f._cols.items()},
                     self.f.index)

    def mean(self):
        return self._m("mean")

    def std(self):
        return self._m("std")

    def sum(self):
        return self._m("sum")


DataFrame = Frame


def history_frame(rows: list[tuple]) -> Frame:
    """rows: (symbol, time: datetime, open, high, low, close, volume) -> Frame indexed by (symbol, time)."""
    rows = sorted(rows, key=lambda r: (str(r[0]), r[1] if isinstance(r[1], datetime) else r[1]))
    return Frame({"open": [r[2] for r in rows], "high": [r[3] for r in rows], "low": [r[4] for r in rows],
                  "close": [r[5] for r in rows], "volume": [r[6] for r in rows]},
                 [(r[0], r[1]) for r in rows])
