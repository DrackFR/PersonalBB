"""Client-side calculations (pq.func.*), computed with pandas after the fetch.

Internal shapes: a point value is a pandas Series indexed by ID; a series value is a Series with a MultiIndex
(ID, DATE). Rules:

  * reducers (avg, median, std, min, max, sum, count, first, last, pct_chg, net_chg) turn a series into one value
    per ID; on a point value they reduce across the universe to one row whose ID is "(all)";
  * diff, pct_diff, shift, rolling and dropna work along each ID's dates (series only, except dropna);
  * zscore is along each ID's dates for a series, across IDs for a point value;
  * rank and cut are across IDs (for a series: across IDs on each date);
  * group/groupavg… aggregate within groups of a classification item (sector…) and give every ID its group's value.
"""

from __future__ import annotations

import math
import operator

from .errors import PandasMissing, QueryError

ALL = "(all)"


def pd():
    try:
        import pandas
    except ImportError:
        raise PandasMissing("pandas is not installed in this Python: DataFrames and pql functions need it "
                            "(install the 'analysis' pack, or use .rows() for plain lists of dicts)") from None
    return pandas


class FuncSpec:
    def __init__(self, impl, n_expr=1, max_args=None, kwargs=(), kind="same", series_only=False, title=""):
        self.impl, self.n_expr, self.kwargs, self.kind = impl, n_expr, tuple(kwargs), kind
        self.max_args = n_expr if max_args is None else max_args
        self.series_only, self.title = series_only, title

    def check(self, name, args, kwargs):
        if len(args) < self.n_expr:
            raise QueryError(f"{name}() needs {self.n_expr} expression argument(s)")
        if len(args) > self.max_args:
            raise QueryError(f"{name}() takes at most {self.max_args} positional arguments")
        bad = [k for k in kwargs if k not in self.kwargs]
        if bad:
            raise QueryError(f"{name}() has no argument {bad[0]!r}" + (f" (arguments: {', '.join(self.kwargs)})"
                                                                         if self.kwargs else ""))
        from .model import Expr
        for a in args[:self.n_expr]:
            if not isinstance(a, Expr):
                raise QueryError(f"{name}(): {a!r} is not a data item or expression")
        for a in list(args[self.n_expr:]) + list(kwargs.values()):
            if isinstance(a, Expr):
                raise QueryError(f"{name}(): {a!r} must be a plain value here, not a data item")

    def kind_of(self, kinds):
        first = kinds[0] if kinds else "point"
        if self.kind == "reduce":
            return "point"
        return first if first != "const" else "point"


# ------------------------------------------------------------------ helpers

def is_series(x) -> bool:
    P = pd()
    return isinstance(x, P.Series) and isinstance(x.index, P.MultiIndex)


def is_point(x) -> bool:
    P = pd()
    return isinstance(x, P.Series) and not isinstance(x.index, P.MultiIndex)


def numeric(x):
    P = pd()
    if isinstance(x, P.Series) and x.dtype == object:
        conv = P.to_numeric(x, errors="coerce")
        if conv.notna().sum() == x.notna().sum():
            return conv
    return x


def _broadcast(p, idx):
    """A point Series spread over a (ID, DATE) index."""
    vals = p.reindex(idx.get_level_values("ID"))
    return vals.set_axis(idx)


def _named(s, name="value"):
    return s.rename(name)


def _cross_one(value):
    P = pd()
    return P.Series([value], index=P.Index([ALL], name="ID"))


# ------------------------------------------------------------------ binary operators

_ARITH = {"+": operator.add, "-": operator.sub, "*": operator.mul, "/": operator.truediv, "**": operator.pow}
_CMP = {">": operator.gt, ">=": operator.ge, "<": operator.lt, "<=": operator.le, "==": operator.eq,
        "!=": operator.ne}


def binop(op: str, a, b):
    P = pd()
    sa, sb = isinstance(a, P.Series), isinstance(b, P.Series)
    if sa and sb:
        if is_series(a) and is_point(b):
            b = _broadcast(b, a.index)
        elif is_point(a) and is_series(b):
            a = _broadcast(a, b.index)
        else:
            a, b = a.align(b, join="outer")
    if op in _ARITH:
        a2 = numeric(a) if sa else a
        b2 = numeric(b) if sb else b
        out = _ARITH[op](a2, b2)
        if isinstance(out, P.Series) and out.dtype.kind == "f":
            out = out.where(~out.isin([math.inf, -math.inf]))
        return out
    if op in _CMP:
        out = _CMP[op](numeric(a) if sa else a, numeric(b) if sb else b)
        if isinstance(out, P.Series):
            out = out.astype("boolean")
            mask = (a.isna() if sa else False) | (b.isna() if sb else False)
            if isinstance(mask, P.Series):
                out = out.mask(mask)
        return out
    if op in ("&", "|"):
        a2 = a.astype("boolean") if sa else a
        b2 = b.astype("boolean") if sb else b
        return (a2 & b2) if op == "&" else (a2 | b2)
    raise QueryError(f"unknown operator {op}")


# ------------------------------------------------------------------ function implementations

def _reducer(series_fn, point_fn=None):
    def f(x):
        x = numeric(x)
        if is_series(x):
            g = x.groupby(level="ID", sort=False)
            return series_fn(g, x)
        if is_point(x):
            if point_fn is None:
                raise QueryError("this function needs a series (give the item dates=…)")
            return _cross_one(point_fn(x))
        raise QueryError("expected a data item")
    return f


def _first(g, x):
    return g.first()


def _last(g, x):
    return g.last()


def _pct_chg(g, x):
    first, last = g.first(), g.last()
    return (last / first.where(first != 0) - 1) * 100


def _net_chg(g, x):
    return g.last() - g.first()


def _need_series(x, name):
    if not is_series(x):
        raise QueryError(f"{name}() needs a series: give the item dates=… (e.g. dates=range(-1y, 0d))")


def f_diff(x, n=1):
    x = numeric(x)
    _need_series(x, "diff")
    return x - x.groupby(level="ID", sort=False).shift(int(n))


def f_pct_diff(x, n=1):
    x = numeric(x)
    _need_series(x, "pct_diff")
    prev = x.groupby(level="ID", sort=False).shift(int(n))
    return (x / prev.where(prev != 0) - 1) * 100


def f_shift(x, n=1):
    _need_series(x, "shift")
    return x.groupby(level="ID", sort=False).shift(int(n))


ROLL_STATS = ("mean", "std", "zscore", "sum", "min", "max", "median")


def f_rolling(x, window=20, stat="mean", min_periods=None):
    x = numeric(x)
    _need_series(x, "rolling")
    stat = str(stat).lower()
    if stat not in ROLL_STATS:
        raise QueryError(f"rolling stat must be one of {', '.join(ROLL_STATS)}")
    w = int(window)
    if w < 1:
        raise QueryError("rolling window must be ≥ 1")
    mp = w if min_periods is None else int(min_periods)
    P = pd()
    parts = []
    for _, s in x.groupby(level="ID", sort=False):
        r = s.rolling(w, min_periods=mp)
        if stat == "zscore":
            sd = r.std()
            parts.append((s - r.mean()) / sd.where(sd != 0))
        else:
            parts.append(getattr(r, stat)())
    return P.concat(parts) if parts else x.iloc[0:0]


def f_zscore(x):
    x = numeric(x)
    if is_series(x):
        g = x.groupby(level="ID", sort=False)
        sd = g.transform("std")
        return (x - g.transform("mean")) / sd.where(sd != 0)
    sd = x.std()
    return (x - x.mean()) / sd if sd and not math.isnan(sd) else x * math.nan


def f_rank(x, ascending=True):
    x = numeric(x)
    asc = _bool(ascending)
    if is_series(x):
        return x.groupby(level="DATE").rank(ascending=asc, method="min")
    return x.rank(ascending=asc, method="min")


def _qcut(s, n):
    P = pd()
    s = s.astype("float64")
    valid = s.dropna()
    if len(valid) < 1:
        return s * math.nan
    k = min(int(n), len(valid))
    try:
        q = P.qcut(valid.rank(method="first"), k, labels=False) + 1
    except ValueError:
        return s * math.nan
    return q.reindex(s.index).astype("float64")


def f_cut(x, n=5):
    x = numeric(x)
    if int(n) < 1:
        raise QueryError("cut() needs n ≥ 1")
    if is_series(x):
        return x.groupby(level="DATE", group_keys=False).apply(lambda s: _qcut(s, n))
    return _qcut(x, n)


GROUP_STATS = ("mean", "median", "sum", "count", "min", "max", "std")


def f_group(x, by, stat="mean"):
    P = pd()
    x = numeric(x)
    stat = str(stat).lower()
    if stat not in GROUP_STATS:
        raise QueryError(f"group stat must be one of {', '.join(GROUP_STATS)}")
    if not is_point(by):
        raise QueryError("group(): the grouping item must be a point item such as sector()")
    if is_series(x):
        keys = P.Series(by.reindex(x.index.get_level_values("ID")).to_numpy(), index=x.index)
        frame = P.DataFrame({"v": x, "g": keys, "d": x.index.get_level_values("DATE")})
        return frame.groupby(["g", "d"], dropna=True)["v"].transform(stat).reindex(x.index)
    keys = by.reindex(x.index)
    frame = P.DataFrame({"v": x, "g": keys})
    return frame.groupby("g", dropna=True)["v"].transform(stat).reindex(x.index)


def _group_alias(stat):
    def f(x, by):
        return f_group(x, by, stat)
    return f


def f_dropna(x):
    return x.dropna()


def f_abs(x):
    return numeric(x).abs()


def f_log(x):
    x = numeric(x).astype("float64")
    return x.where(x > 0).apply(math.log)


def f_not(x):
    return ~x.astype("boolean")


def _bool(v) -> bool:
    if isinstance(v, str):
        return v.strip().lower() in ("1", "true", "yes", "y", "asc", "ascending")
    return bool(v)


FUNCS: dict[str, FuncSpec] = {
    "avg": FuncSpec(_reducer(lambda g, x: g.mean(), lambda x: x.mean()), kind="reduce"),
    "median": FuncSpec(_reducer(lambda g, x: g.median(), lambda x: x.median()), kind="reduce"),
    "std": FuncSpec(_reducer(lambda g, x: g.std(), lambda x: x.std()), kind="reduce"),
    "min": FuncSpec(_reducer(lambda g, x: g.min(), lambda x: x.min()), kind="reduce"),
    "max": FuncSpec(_reducer(lambda g, x: g.max(), lambda x: x.max()), kind="reduce"),
    "sum": FuncSpec(_reducer(lambda g, x: g.sum(min_count=1), lambda x: x.sum(min_count=1)), kind="reduce"),
    "count": FuncSpec(_reducer(lambda g, x: g.count(), lambda x: x.count()), kind="reduce"),
    "first": FuncSpec(_reducer(_first), kind="reduce", series_only=True),
    "last": FuncSpec(_reducer(_last), kind="reduce", series_only=True),
    "pct_chg": FuncSpec(_reducer(_pct_chg), kind="reduce", series_only=True),
    "net_chg": FuncSpec(_reducer(_net_chg), kind="reduce", series_only=True),
    "diff": FuncSpec(f_diff, max_args=2, kwargs=("n",), series_only=True),
    "pct_diff": FuncSpec(f_pct_diff, max_args=2, kwargs=("n",), series_only=True),
    "shift": FuncSpec(f_shift, max_args=2, kwargs=("n",), series_only=True),
    "rolling": FuncSpec(f_rolling, max_args=4, kwargs=("window", "stat", "min_periods"), series_only=True),
    "zscore": FuncSpec(f_zscore),
    "rank": FuncSpec(f_rank, max_args=2, kwargs=("ascending",)),
    "cut": FuncSpec(f_cut, max_args=2, kwargs=("n",)),
    "group": FuncSpec(f_group, n_expr=2, max_args=3, kwargs=("stat",)),
    "groupavg": FuncSpec(_group_alias("mean"), n_expr=2),
    "groupmedian": FuncSpec(_group_alias("median"), n_expr=2),
    "groupsum": FuncSpec(_group_alias("sum"), n_expr=2),
    "groupcount": FuncSpec(_group_alias("count"), n_expr=2),
    "dropna": FuncSpec(f_dropna),
    "abs": FuncSpec(f_abs),
    "log": FuncSpec(f_log),
    "not_": FuncSpec(f_not),
}
# names exposed as pq.func.<name> and in query strings (not_ is the ~ operator)
PUBLIC = [n for n in FUNCS if n != "not_"]


# ------------------------------------------------------------------ evaluation

def to_pandas(data):
    """ItemData -> Series (point: index ID; series: MultiIndex ID, DATE)."""
    P = pd()
    if data.mode == "series":
        rows = [r for r in data.rows if r.get("value") is not None]
        idx = P.MultiIndex.from_arrays([[r["ID"] for r in rows], P.to_datetime([r["DATE"] for r in rows])],
                                       names=["ID", "DATE"])
        s = P.Series([r["value"] for r in rows], index=idx, dtype=_dtype([r["value"] for r in rows]))
        return s.sort_index()
    rows = data.rows
    return P.Series([r.get("value") for r in rows], index=P.Index([r["ID"] for r in rows], name="ID"),
                    dtype=_dtype([r.get("value") for r in rows]))


def _dtype(vals):
    if all(v is None or (isinstance(v, (int, float)) and not isinstance(v, bool)) for v in vals):
        return "float64"
    return object


def evaluate(expr, data: dict):
    from .model import BinOp, Const, DataItem, Func
    if isinstance(expr, DataItem):
        return to_pandas(data[expr.key()])
    if isinstance(expr, Const):
        return expr.value
    if isinstance(expr, BinOp):
        return binop(expr.op, evaluate(expr.left, data), evaluate(expr.right, data))
    if isinstance(expr, Func):
        n = expr.spec.n_expr
        args = [evaluate(a, data) for a in expr.args[:n]] + list(expr.args[n:])
        out = expr.spec.impl(*args, **expr.kwargs)
        return out
    raise QueryError(f"cannot evaluate {expr!r}")


def to_rows(value, label: str) -> list[dict]:
    """A computed Series (or scalar) -> rows of {ID, [DATE], label}."""
    P = pd()
    if not isinstance(value, P.Series):
        return [{"ID": ALL, label: _py(value)}]
    out = []
    if isinstance(value.index, P.MultiIndex):
        for (sid, dt), v in value.items():
            out.append({"ID": sid, "DATE": P.Timestamp(dt).date().isoformat(), label: _py(v)})
    else:
        for sid, v in value.items():
            out.append({"ID": sid, label: _py(v)})
    return out


def _py(v):
    P = pd()
    try:
        if v is None or v is P.NA or (isinstance(v, float) and math.isnan(v)):
            return None
    except (TypeError, ValueError):
        pass
    if hasattr(v, "item"):
        try:
            v = v.item()
        except (ValueError, AttributeError):
            pass
    if isinstance(v, float) and math.isnan(v):
        return None
    return v
