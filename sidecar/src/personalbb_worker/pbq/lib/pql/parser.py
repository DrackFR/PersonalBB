"""Query strings: get(...) for(...) [with(...)] -> Request. A hand-written tokenizer and recursive-descent parser
(no eval/exec).

    query    := clause clause [clause]           get(...) and for(...) required, with(...) optional, any order
    get      := 'get' '(' item (',' item)* ')'     item := [label '='] expr ; label := NAME | STRING
    for      := 'for' '(' universe ')'
    with     := 'with' '(' [NAME '=' value (',' NAME '=' value)*] ')'
    expr     := or ;  or := and (('or' | '|') and)* ;  and := not (('and' | '&') not)*
    not      := ('not' | '~') not | cmp ;  cmp := sum [('>'|'>='|'<'|'<='|'=='|'!=') sum]
    sum      := prod (('+'|'-') prod)* ;  prod := unary (('*'|'/') unary)*
    unary    := '-' unary | power ;  power := atom [('^' | '**') unary]
    atom     := NUMBER | STRING | DATE | RELDATE | '[' [value (',' value)*] ']' | '(' expr ')'
              | NAME [ '(' [arg (',' arg)*] ')' ] ;  arg := [NAME '='] expr

Relative dates: an integer followed by d, w, m or y (-90d, -6m, -1y, 0d). ISO dates: 2024-01-31.
A bare name is a data item; as a keyword value (fill=prev) a name that is not a data item is a word.
"""

from __future__ import annotations

import re

from . import catalog
from .dates import DateRange, RelDate, as_range
from .errors import QueryError
from .model import BinOp, Const, DataItem, Expr, Func, Request, Universe, as_universe, wrap

TOKEN = re.compile(r"""
    (?P<ws>\s+)
  | (?P<date>\d{4}-\d{2}-\d{2}(?![\w-]))
  | (?P<rel>\d{1,5}[dwmyDWMY](?![\w.]))
  | (?P<num>(?:\d+\.\d*|\.\d+|\d+)(?:[eE][+-]?\d+)?(?![\w.]))
  | (?P<str>'(?:[^'\\]|\\.)*'|"(?:[^"\\]|\\.)*")
  | (?P<name>[A-Za-z_][A-Za-z0-9_]*)
  | (?P<op>\*\*|>=|<=|==|!=|[-+*/^(),=\[\]<>&|~])
""", re.VERBOSE)

KEYWORDS = {"and", "or", "not", "true", "false", "null", "none"}


class Tok:
    __slots__ = ("kind", "value", "pos")

    def __init__(self, kind, value, pos):
        self.kind, self.value, self.pos = kind, value, pos

    def __repr__(self):
        return f"{self.kind}:{self.value!r}@{self.pos}"


def tokenize(text: str) -> list[Tok]:
    out, i = [], 0
    while i < len(text):
        m = TOKEN.match(text, i)
        if not m:
            ch = text[i]
            if ch in "'\"":
                raise QueryError("unterminated string", i, text)
            raise QueryError(f"unexpected character {ch!r}", i, text)
        kind = m.lastgroup
        v = m.group(kind)
        if kind == "str":
            v = re.sub(r"\\(.)", r"\1", v[1:-1])
        if kind != "ws":
            out.append(Tok(kind, v, i))
        i = m.end()
    out.append(Tok("end", None, len(text)))
    return out


class Parser:
    def __init__(self, svc, text: str):
        self.svc, self.text = svc, text
        self.toks = tokenize(text)
        self.i = 0

    # -------------------------------------------------------------- token helpers
    @property
    def tok(self) -> Tok:
        return self.toks[self.i]

    def err(self, msg, tok: Tok | None = None):
        return QueryError(msg, (tok or self.tok).pos, self.text)

    def at(self, kind, value=None) -> bool:
        t = self.tok
        return t.kind == kind and (value is None or t.value == value)

    def at_op(self, *values) -> bool:
        return self.tok.kind == "op" and self.tok.value in values

    def at_word(self, *words) -> bool:
        return self.tok.kind == "name" and self.tok.value.lower() in words

    def take(self) -> Tok:
        t = self.tok
        self.i += 1
        return t

    def expect_op(self, value):
        if not self.at_op(value):
            got = "end of query" if self.tok.kind == "end" else repr(self.tok.value)
            raise self.err(f"expected {value!r}, found {got}")
        return self.take()

    # -------------------------------------------------------------- query
    def query(self) -> Request:
        clauses: dict[str, tuple] = {}
        while not self.at("end"):
            if not self.at("name") or self.tok.value.lower() not in ("get", "for", "with"):
                raise self.err("expected get(...), for(...) or with(...)")
            t = self.take()
            word = t.value.lower()
            if word in clauses:
                raise self.err(f"{word}(...) appears twice", t)
            self.expect_op("(")
            if word == "get":
                clauses[word] = (self.get_items(), t)
            elif word == "for":
                clauses[word] = (self.universe(), t)
            else:
                clauses[word] = (self.kwargs_until_close(), t)
            self.expect_op(")")
        if "get" not in clauses:
            raise QueryError("missing get(...): say which data items to fetch", len(self.text), self.text)
        if "for" not in clauses:
            raise QueryError("missing for(...): say for which securities (e.g. for(members('IBOV')))",
                             len(self.text), self.text)
        try:
            return Request(clauses["for"][0], clauses["get"][0], clauses.get("with", ({}, None))[0])
        except QueryError as e:
            if e.pos is None:
                raise QueryError(str(e), (clauses.get("with") or clauses["get"])[1].pos, self.text) from None
            raise

    def get_items(self) -> dict:
        items: dict = {}
        if self.at_op(")"):
            raise self.err("get() is empty: name at least one data item")
        while True:
            start = self.tok
            label = None
            nxt = self.toks[self.i + 1]
            if self.tok.kind in ("name", "str") and nxt.kind == "op" and nxt.value == "=":
                label = self.take().value
                self.take()
            e = self.expr()
            if not isinstance(e, Expr) or isinstance(e, Const):
                raise self.err("get() takes data items and expressions", start)
            label = label if label is not None else e.label()
            base, n = label, 2
            while label in items:
                label, n = f"{base}_{n}", n + 1
            items[label] = e
            if self.at_op(","):
                self.take()
                continue
            return items

    def kwargs_until_close(self) -> dict:
        out: dict = {}
        while not self.at_op(")"):
            if not self.at("name"):
                raise self.err("expected name=value")
            name = self.take()
            self.expect_op("=")
            out[name.value] = self.value()
            if self.at_op(","):
                self.take()
            elif not self.at_op(")"):
                raise self.err("expected ',' or ')'")
        return out

    # -------------------------------------------------------------- universes
    def universe(self) -> Universe:
        t = self.tok
        if t.kind == "str":
            self.take()
            return as_universe([t.value])
        if self.at_op("["):
            return as_universe(self.list_literal())
        if t.kind != "name":
            raise self.err("expected a universe such as members('IBOV') or ['PETR4', 'VALE3']")
        name = t.value
        self.take()
        if not self.at_op("("):
            raise self.err(f"expected '(' after {name}")
        self.take()
        lname = name.lower()
        if lname == "filter":
            base = self.universe()
            self.expect_op(",")
            cond = self.expr()
            if not isinstance(cond, Expr):
                raise self.err("filter() needs a condition such as market_cap > 1e10")
            if self.at_op(","):
                self.take()
            self.expect_op(")")
            return base.filter(cond)
        if lname in ("union", "intersect", "difference"):
            parts = [self.universe()]
            while self.at_op(","):
                self.take()
                if self.at_op(")"):
                    break
                parts.append(self.universe())
            self.expect_op(")")
            if len(parts) < 2:
                raise self.err(f"{lname}() needs two universes", t)
            u = parts[0]
            for p in parts[1:]:
                u = u | p if lname == "union" else (u & p if lname == "intersect" else u - p)
            return u
        builder = getattr(self.svc.univ, lname, None) if lname in UNIVERSE_NAMES else None
        if builder is None:
            raise self.err(f"unknown universe {name!r}{catalog.suggest(lname, UNIVERSE_NAMES)}", t)
        args, kwargs = self.call_args(word_values=True)
        try:
            return builder(*args, **kwargs)
        except TypeError as e:
            raise self.err(f"{name}(): {e}", t) from None

    def list_literal(self) -> list:
        self.expect_op("[")
        out = []
        while not self.at_op("]"):
            out.append(self.value())
            if self.at_op(","):
                self.take()
            elif not self.at_op("]"):
                raise self.err("expected ',' or ']'")
        self.take()
        return out

    # -------------------------------------------------------------- values and expressions
    def value(self):
        """A keyword or list value: an expression, a word, a date, a range or a list."""
        if self.at_op("["):
            return self.list_literal()
        if self.tok.kind == "name" and self.toks[self.i + 1].kind in ("op", "end") and \
                self.toks[self.i + 1].value in (",", ")", "]", None):
            t = self.tok
            low = t.value.lower()
            if t.value not in catalog.items() and low not in KEYWORDS:
                self.take()
                return t.value
        v = self.expr(word_ok=True)
        return v.value if isinstance(v, Const) else v

    def call_args(self, word_values=False) -> tuple[list, dict]:
        args, kwargs = [], {}
        while not self.at_op(")"):
            nxt = self.toks[self.i + 1]
            if self.at("name") and nxt.kind == "op" and nxt.value == "=":
                k = self.take().value
                self.take()
                if k in kwargs:
                    raise self.err(f"argument {k} given twice")
                kwargs[k] = self.value()
            else:
                if kwargs:
                    raise self.err("positional argument after a named one")
                args.append(self.value() if word_values else self.expr())
            if self.at_op(","):
                self.take()
            elif not self.at_op(")"):
                raise self.err("expected ',' or ')'")
        self.take()
        return args, kwargs

    def expr(self, word_ok=False):
        return self.or_()

    def or_(self):
        left = self.and_()
        while self.at_op("|") or self.at_word("or"):
            t = self.take()
            left = self.binop("|", left, self.and_(), t)
        return left

    def and_(self):
        left = self.not_()
        while self.at_op("&") or self.at_word("and"):
            t = self.take()
            left = self.binop("&", left, self.not_(), t)
        return left

    def not_(self):
        if self.at_op("~") or self.at_word("not"):
            t = self.take()
            v = self.not_()
            if not isinstance(v, Expr) or isinstance(v, Const):
                raise self.err("'not' needs a condition", t)
            return ~v
        return self.cmp()

    def cmp(self):
        left = self.sum_()
        if self.at_op(">", ">=", "<", "<=", "==", "!="):
            t = self.take()
            left = self.binop(t.value, left, self.sum_(), t)
            if self.at_op(">", ">=", "<", "<=", "==", "!="):
                raise self.err("chained comparisons are not supported: use & between two comparisons")
        return left

    def sum_(self):
        left = self.prod()
        while self.at_op("+", "-"):
            t = self.take()
            left = self.binop(t.value, left, self.prod(), t)
        return left

    def prod(self):
        left = self.unary()
        while self.at_op("*", "/"):
            t = self.take()
            left = self.binop(t.value, left, self.unary(), t)
        return left

    def unary(self):
        if self.at_op("-", "+"):
            t = self.take()
            v = self.unary()
            if t.value == "+":
                return v
            if isinstance(v, RelDate):
                return -v
            if isinstance(v, Const):
                return Const(-v.value)
            if isinstance(v, Expr):
                return -v
            raise self.err("'-' needs a number, a relative date or an expression", t)
        return self.power()

    def power(self):
        base = self.atom()
        if self.at_op("^", "**"):
            t = self.take()
            base = self.binop("**", base, self.unary(), t)
        return base

    def binop(self, op, a, b, t):
        if isinstance(a, Const) and isinstance(b, Const):
            import operator as o
            fn = {"+": o.add, "-": o.sub, "*": o.mul, "/": o.truediv, "**": o.pow}.get(op)
            if fn is not None:
                try:
                    return Const(fn(a.value, b.value))
                except ZeroDivisionError:
                    raise self.err("division by zero", t) from None
        for v in (a, b):
            if not isinstance(v, Expr):
                raise self.err(f"{op!r} works on numbers and data items, not on {v!r}", t)
        return BinOp(op, a, b)

    def atom(self):
        t = self.tok
        if t.kind == "num":
            self.take()
            f = float(t.value)
            return Const(int(f) if f.is_integer() and re.fullmatch(r"\d+", t.value) else f)
        if t.kind == "rel":
            self.take()
            return RelDate(int(t.value[:-1]), t.value[-1])
        if t.kind == "date":
            self.take()
            from datetime import date
            try:
                return date.fromisoformat(t.value)
            except ValueError:
                raise self.err(f"invalid date {t.value}", t) from None
        if t.kind == "str":
            self.take()
            return t.value
        if self.at_op("("):
            self.take()
            v = self.expr()
            self.expect_op(")")
            return v
        if self.at_op("["):
            return self.list_literal()
        if t.kind == "name":
            return self.name()
        if t.kind == "end":
            raise self.err("unexpected end of query")
        raise self.err(f"unexpected {t.value!r}")

    def name(self):
        t = self.take()
        name, low = t.value, t.value.lower()
        if low == "true":
            return Const(True)
        if low == "false":
            return Const(False)
        if low in ("null", "none"):
            return None
        call = self.at_op("(")
        if low == "range" and call:
            self.take()
            args, kwargs = self.call_args(word_values=True)
            try:
                return DateRange(*args, **kwargs)
            except TypeError:
                raise self.err("range(start, end): two dates such as range(-1y, 0d)", t) from None
            except QueryError as e:
                raise self.err(str(e), t) from None
        if name in catalog.items():
            item = DataItem(name)
            if call:
                self.take()
                args, kwargs = self.call_args(word_values=True)
                if args:
                    raise self.err(f"{name}(...) takes named parameters only, e.g. {name}(dates=range(-1y, 0d))", t)
                try:
                    return item(**kwargs)
                except QueryError as e:
                    raise self.err(str(e), t) from None
            return item
        from .calc import PUBLIC
        if low in PUBLIC:
            if not call:
                raise self.err(f"{name} is a function: call it as {name}(...)", t)
            self.take()
            args, kwargs = self.call_args(word_values=True)
            try:
                return Func(low, args, kwargs)
            except QueryError as e:
                raise self.err(str(e), t) from None
        raise self.err(f"unknown name {name!r}" + catalog.suggest(name, list(catalog.items()) + PUBLIC), t)


UNIVERSE_NAMES = ("members", "list", "series", "eco", "tesouro", "debentures", "curve", "funds", "portfolio")


def parse(svc, text: str) -> Request:
    if not isinstance(text, str) or not text.strip():
        raise QueryError("empty query")
    return Parser(svc, text).query()


def parse_expr(svc, text: str):
    """One expression (for tests and pq.expr('...'))."""
    p = Parser(svc, text)
    v = p.expr()
    if not p.at("end"):
        raise p.err("unexpected text after the expression")
    return v


_ = (wrap, as_range)
