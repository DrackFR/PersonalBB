"""Lazy expressions (data items, functions, arithmetic), universes and requests."""

from __future__ import annotations

from . import catalog
from .dates import DateRange, as_range
from .errors import QueryError

COMMON_PARAMS = ("dates", "fill", "per", "currency")
FILL = ("prev", "na")
PERS = ("D", "W", "M", "Q", "Y")
CURRENCIES = ("BRL", "USD", "EUR")


def _lit(v) -> str:
    if isinstance(v, str):
        return "'" + v.replace("\\", "\\\\").replace("'", "\\'") + "'"
    if isinstance(v, (list, tuple)):
        return "[" + ", ".join(_lit(x) for x in v) + "]"
    if isinstance(v, bool):
        return "true" if v else "false"
    return repr(v)


def wrap(v) -> "Expr":
    if isinstance(v, Expr):
        return v
    if isinstance(v, bool) or not isinstance(v, (int, float)):
        raise QueryError(f"cannot use {v!r} in an expression (numbers and data items only)")
    return Const(v)


class Expr:
    """Base of every lazy expression. Arithmetic (+ - * / ** and unary -), comparisons (> >= < <= == !=) and
    logic (& | ~) build new expressions; nothing is fetched until Service.execute."""

    __hash__ = object.__hash__

    def _bin(self, op, other, swap=False):
        a, b = (wrap(other), self) if swap else (self, wrap(other))
        return BinOp(op, a, b)

    def __add__(self, o): return self._bin("+", o)
    def __radd__(self, o): return self._bin("+", o, True)
    def __sub__(self, o): return self._bin("-", o)
    def __rsub__(self, o): return self._bin("-", o, True)
    def __mul__(self, o): return self._bin("*", o)
    def __rmul__(self, o): return self._bin("*", o, True)
    def __truediv__(self, o): return self._bin("/", o)
    def __rtruediv__(self, o): return self._bin("/", o, True)
    def __pow__(self, o): return self._bin("**", o)
    def __rpow__(self, o): return self._bin("**", o, True)
    def __neg__(self): return BinOp("*", Const(-1), self)
    def __pos__(self): return self
    def __gt__(self, o): return self._bin(">", o)
    def __ge__(self, o): return self._bin(">=", o)
    def __lt__(self, o): return self._bin("<", o)
    def __le__(self, o): return self._bin("<=", o)
    def __eq__(self, o): return self._bin("==", o)  # noqa: E704
    def __ne__(self, o): return self._bin("!=", o)
    def __and__(self, o): return self._bin("&", o)
    def __rand__(self, o): return self._bin("&", o, True)
    def __or__(self, o): return self._bin("|", o)
    def __ror__(self, o): return self._bin("|", o, True)
    def __invert__(self): return Func("not_", [self], {})

    def __bool__(self):
        raise TypeError("a pql expression has no truth value before it runs: combine conditions with & and | "
                        "(not `and`/`or`) and pass them to univ.filter(...) or pq.execute(...)")

    def leaves(self):
        """Every DataItem in the expression."""
        return []

    def has_functions(self) -> bool:
        return True

    def label(self) -> str:
        return repr(self)

    def bind(self, with_params: dict) -> "Expr":
        """A copy with request-wide parameters applied to every data item."""
        return self


class Const(Expr):
    def __init__(self, value):
        self.value = value

    def __repr__(self):
        return _lit(self.value)

    def has_functions(self):
        return False

    def kind(self):
        return "const"


class DataItem(Expr):
    """One catalogue data item with its parameters (pq.data.px_last(dates=...))."""

    def __init__(self, name: str, params: dict | None = None, spec: dict | None = None):
        if spec is None:
            spec = catalog.items().get(name)
            if spec is None:
                raise QueryError(f"unknown data item {name!r}{catalog.suggest(name, catalog.items())}")
        self.name, self.spec = name, spec
        self.params = {}
        allowed = {p["name"]: p for p in spec.get("params", [])}
        for k, v in (params or {}).items():
            if k == "dates" and k not in allowed:
                raise QueryError(f"{name} has no history (dates= does not apply; it returns one value per security)")
            if k not in allowed:
                raise QueryError(f"{name} has no parameter {k!r} (parameters: {', '.join(allowed) or 'none'})")
            self.params[k] = _check_param(name, allowed[k], v)
        self.bound = False

    def __call__(self, **params):
        return DataItem(self.name, {**self.params, **params}, self.spec)

    def __repr__(self):
        if not self.params:
            return self.name
        return f"{self.name}({', '.join(f'{k}={_param_repr(v)}' for k, v in self.params.items())})"

    def label(self):
        return self.name

    def leaves(self):
        return [self]

    def has_functions(self):
        return False

    def accepts(self, param: str) -> bool:
        return any(p["name"] == param for p in self.spec.get("params", []))

    def bind(self, with_params: dict):
        merged = {}
        for p in self.spec.get("params", []):
            n = p["name"]
            if n in self.params:
                merged[n] = self.params[n]
            elif n in with_params:
                merged[n] = _check_param(self.name, p, with_params[n])
            else:
                merged[n] = _check_param(self.name, p, p.get("default"))
        out = DataItem(self.name, None, self.spec)
        out.params, out.bound = merged, True
        return out

    def key(self) -> tuple:
        return self.name, tuple(sorted((k, _param_repr(v)) for k, v in self.params.items()))

    def mode(self) -> str:
        """'series' or 'point' once bound."""
        src = self.spec["source"]
        if self.params.get("dates") is not None and "history" in src:
            return "series"
        if "point" not in src:
            return "series"
        if self.params.get("dates") is not None:
            raise QueryError(f"{self.name} has no history (dates= does not apply)")
        return "point"

    def kind(self):
        return self.mode() if self.bound else ("series" if self.params.get("dates") is not None or
                                                "point" not in self.spec["source"] else "point")


def _param_repr(v):
    if isinstance(v, DateRange):
        return repr(v)
    return _lit(v)


def _check_param(item: str, p: dict, v):
    name = p["name"]
    if v is None:
        return None
    if name == "dates":
        if "history" not in _spec_source(item) and v is not None:
            raise QueryError(f"{item} has no history (dates= does not apply)")
        return as_range(v)
    if name == "fill":
        v = str(v).lower()
        if v not in FILL:
            raise QueryError(f"fill must be one of {', '.join(FILL)} (got {v!r})")
        return v
    if name == "per":
        v = str(v).upper()[:1]
        if v not in PERS:
            raise QueryError(f"per must be one of {', '.join(PERS)}")
        return v
    if name == "currency":
        v = str(v).upper()
        if v not in CURRENCIES:
            raise QueryError(f"currency must be one of {', '.join(CURRENCIES)} (got {v!r})")
        return v
    vals = p.get("values")
    if vals is not None:
        sv = str(v) if not isinstance(v, bool) else ("true" if v else "false")
        ok = list(vals)
        match = next((x for x in ok if x.lower() == sv.lower()), None)
        if match is None:
            raise QueryError(f"{item}: {name} must be one of {', '.join(ok)} (got {v!r})")
        return match
    if isinstance(v, (list, tuple, dict)):
        raise QueryError(f"{item}: {name} takes a single value")
    return v


def _spec_source(item: str) -> dict:
    return catalog.items()[item]["source"]


class BinOp(Expr):
    def __init__(self, op: str, left: Expr, right: Expr):
        self.op, self.left, self.right = op, left, right

    def __repr__(self):
        def side(e):
            return f"({e!r})" if isinstance(e, BinOp) else repr(e)
        return f"{side(self.left)} {self.op} {side(self.right)}"

    def leaves(self):
        return self.left.leaves() + self.right.leaves()

    def bind(self, wp):
        return BinOp(self.op, self.left.bind(wp), self.right.bind(wp))

    def kind(self):
        kinds = {self.left.kind(), self.right.kind()}
        return "series" if "series" in kinds else "point" if "point" in kinds else "const"


class Func(Expr):
    """A client-side calculation (pq.func.*) over expressions, computed with pandas after the fetch."""

    def __init__(self, name: str, args: list, kwargs: dict):
        from . import calc
        if name not in calc.FUNCS:
            raise QueryError(f"unknown function {name!r}{catalog.suggest(name, calc.FUNCS)}")
        spec = calc.FUNCS[name]
        self.name, self.spec = name, spec
        args = [a.value if isinstance(a, Const) and i >= spec.n_expr else a for i, a in enumerate(args)]
        self.args = [a if isinstance(a, Expr) or i >= spec.n_expr else wrap(a) for i, a in enumerate(args)]
        self.kwargs = {k: v.value if isinstance(v, Const) else v for k, v in kwargs.items()}
        spec.check(name, self.args, self.kwargs)

    def __repr__(self):
        if self.name == "not_":
            return f"~({self.args[0]!r})"
        parts = [repr(a) if isinstance(a, Expr) else _lit(a) for a in self.args]
        parts += [f"{k}={_lit(v) if not isinstance(v, Expr) else repr(v)}" for k, v in self.kwargs.items()]
        return f"{self.name}({', '.join(parts)})"

    def leaves(self):
        out = []
        for a in list(self.args) + list(self.kwargs.values()):
            if isinstance(a, Expr):
                out += a.leaves()
        return out

    def bind(self, wp):
        return Func(self.name, [a.bind(wp) if isinstance(a, Expr) else a for a in self.args],
                    {k: v.bind(wp) if isinstance(v, Expr) else v for k, v in self.kwargs.items()})

    def kind(self):
        return self.spec.kind_of([a.kind() if isinstance(a, Expr) else "const" for a in self.args])


# ------------------------------------------------------------------ universes

class Universe:
    """A set of security ids, resolved when the request runs."""

    def filter(self, condition: Expr) -> "Universe":
        """Keep the ids where `condition` (a point expression such as pq.data.market_cap() > 1e10) is true."""
        if not isinstance(condition, Expr):
            raise QueryError("filter() takes a pql condition such as pq.data.market_cap() > 1e10")
        return Filtered(self, condition)

    def __or__(self, other):
        return SetOp("union", self, as_universe(other))

    def __and__(self, other):
        return SetOp("intersect", self, as_universe(other))

    def __sub__(self, other):
        return SetOp("difference", self, as_universe(other))


class ListUniverse(Universe):
    def __init__(self, ids, name: str = "list"):
        if isinstance(ids, str):
            ids = [x for x in ids.replace(";", ",").split(",")]
        ids = [str(i).strip() for i in ids if str(i).strip()]
        if not ids:
            raise QueryError("empty universe: give at least one id")
        self.ids, self.name = list(dict.fromkeys(ids)), name

    def __repr__(self):
        return f"{self.name}({_lit(self.ids)})"

    def resolve(self, svc):
        return list(self.ids), {"universe": repr(self)}


class RouteUniverse(Universe):
    """Ids read from a worker route: rows under `rows` (dotted path), id under `id_key`, optional row filter."""

    def __init__(self, name: str, args: tuple, path: str, query: dict, rows: str, id_key: str,
                 where: dict | None = None, columns: bool = False):
        self.name, self.args, self.path, self.query = name, args, path, query
        self.rows, self.id_key, self.where, self.columns = rows, id_key, where or {}, columns

    def __repr__(self):  # args: values (positional) or (name, value) pairs
        parts = [f"{a[0]}={_lit(a[1])}" if isinstance(a, tuple) else _lit(a) for a in self.args]
        return f"{self.name}({', '.join(parts)})"

    def resolve(self, svc):
        d = svc.transport.get(self.path, self.query, svc.timeout)
        from .fetch import dig, table_rows
        rows = table_rows(d, self.rows, self.columns)
        out = []
        for r in rows:
            if not isinstance(r, dict) or not r.get(self.id_key):
                continue
            if any(str(r.get(k) or "").lower() != str(v).lower() for k, v in self.where.items() if v is not None):
                continue
            if r.get("qty") is not None and self.name == "portfolio" and not r.get("qty"):
                continue
            out.append(str(r[self.id_key]))
        meta = {"universe": repr(self), "route": self.path}
        for k in ("source", "date", "ingested_at", "stale", "anbima_date", "base_date"):
            if isinstance(d, dict) and d.get(k) is not None:
                meta[k] = d[k]
        if isinstance(d, dict) and d.get("truncated"):
            meta["truncated"] = True
        _ = dig
        return list(dict.fromkeys(out)), meta


class Filtered(Universe):
    def __init__(self, base: Universe, cond: Expr):
        self.base, self.cond = base, cond

    def __repr__(self):
        return f"filter({self.base!r}, {self.cond!r})"

    def resolve(self, svc):
        ids, meta = self.base.resolve(svc)
        keep, errors = svc._filter_ids(ids, self.cond, meta)
        return keep, {**meta, "universe": repr(self), "filtered_out": len(ids) - len(keep), "filter_errors": errors}


class SetOp(Universe):
    def __init__(self, op: str, a: Universe, b: Universe):
        self.op, self.a, self.b = op, a, b

    def __repr__(self):
        return f"{self.op}({self.a!r}, {self.b!r})"

    def resolve(self, svc):
        a, ma = self.a.resolve(svc)
        b, mb = self.b.resolve(svc)
        if ma.get("frozen") != mb.get("frozen"):
            raise QueryError("Cannot mix different snapshots or current and historical universes")
        sb, sa = {x.upper() for x in b}, {x.upper() for x in a}
        if self.op == "union":
            out = a + [x for x in b if x.upper() not in sa]
        elif self.op == "intersect":
            out = [x for x in a if x.upper() in sb]
        else:
            out = [x for x in a if x.upper() not in sb]
        return out, {"universe": repr(self), "parts": [ma, mb], **({"frozen": ma["frozen"]} if "frozen" in ma else {})}


def as_universe(u) -> Universe:
    if isinstance(u, Universe):
        return u
    if isinstance(u, (str, list, tuple)):
        return ListUniverse(u)
    raise QueryError(f"not a universe: {u!r} (use pq.univ.list([...]), pq.univ.members('IBOV'), …)")


# ------------------------------------------------------------------ request

class Request:
    """What to fetch (items), for which ids (universe) and with which request-wide parameters.

    items: one expression, a list of expressions (labelled by their text) or a dict {label: expression}.
    with_params: applied to every data item that has the parameter (dates, fill, per, currency, period…), unless the
    item sets it itself."""

    def __init__(self, universe, items, with_params: dict | None = None):
        self.universe = as_universe(universe)
        if isinstance(items, Expr):
            items = [items]
        if isinstance(items, dict):
            pairs = list(items.items())
        elif isinstance(items, (list, tuple)):
            pairs = [(e.label() if isinstance(e, Expr) else None, e) for e in items]
        else:
            raise QueryError("items must be an expression, a list of expressions or a dict {label: expression}")
        if not pairs:
            raise QueryError("a request needs at least one item")
        seen, out = set(), []
        for label, e in pairs:
            if not isinstance(e, Expr):
                raise QueryError(f"not a pql expression: {e!r}")
            if isinstance(e, Const):
                raise QueryError(f"{e!r} is a constant, not a data item")
            label = str(label)
            base, n = label, 2
            while label in seen:
                label, n = f"{base}_{n}", n + 1
            seen.add(label)
            out.append((label, e))
        self.items = out
        self.with_params = dict(with_params or {})
        self._validate_with()

    def _validate_with(self):
        known = set(COMMON_PARAMS)
        for e in [e for _, e in self.items] + _filter_conds(self.universe):
            for leaf in e.leaves():
                known |= {p["name"] for p in leaf.spec.get("params", [])}
        bad = [k for k in self.with_params if k not in known]
        if bad:
            raise QueryError(f"unknown with() parameter(s): {', '.join(bad)} (no requested item takes them)")
        if "dates" in self.with_params:
            self.with_params["dates"] = as_range(self.with_params["dates"])

    def __repr__(self):
        get = ", ".join(repr(e) if lbl == e.label() else f"{_lit(lbl)}={e!r}" for lbl, e in self.items)
        w = ", ".join(f"{k}={_param_repr(v)}" for k, v in self.with_params.items())
        return f"get({get}) for({self.universe!r})" + (f" with({w})" if w else "")

    def to_string(self) -> str:
        return repr(self)


def _filter_conds(u) -> list:
    if isinstance(u, Filtered):
        return [u.cond] + _filter_conds(u.base)
    if isinstance(u, SetOp):
        return _filter_conds(u.a) + _filter_conds(u.b)
    return []
