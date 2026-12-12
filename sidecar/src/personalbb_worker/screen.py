"""Screening expression grammar with explicit missing-data handling.

    expr   := or
    or     := and ("or" and)*
    and    := not ("and" not)*
    not    := "not" not | cmp
    cmp    := sum (("<"|"<="|">"|">="|"="|"!=") sum)?
    sum    := prod (("+"|"-") prod)*
    prod   := unary (("*"|"/") unary)*
    unary  := "-" unary | atom
    atom   := NUMBER["%"] | NAME | "(" expr ")"

Each comparison reports coverage (companies where all referenced metrics
exist). Missing policy: 'exclude' drops a company from results; 'fail' treats
the criterion as false (the company is reported as failing).
"""

import json
import operator
import re

from . import store

_TOKEN = re.compile(r"\s*(?:(\d+(?:\.\d+)?%?)|([A-Za-z_][A-Za-z0-9_]*)|(<=|>=|!=|[<>=()+\-*/]))")
_CMP = {"<": operator.lt, "<=": operator.le, ">": operator.gt, ">=": operator.ge, "=": operator.eq, "!=": operator.ne}
_ARITH = {"+": operator.add, "-": operator.sub, "*": operator.mul, "/": operator.truediv}


class Missing(Exception):
    pass


def tokenize(s: str) -> list[str]:
    pos, out = 0, []
    s = s.strip()
    while pos < len(s):
        m = _TOKEN.match(s, pos)
        if not m or m.end() == pos:
            raise ValueError(f"caractere inesperado em '{s[pos:pos + 10]}' / unexpected character at '{s[pos:pos + 10]}'")
        out.append(m.group(0).strip())
        pos = m.end()
    return out


class Parser:
    def __init__(self, tokens):
        self.t = tokens
        self.i = 0
        self.comparisons = []

    def peek(self):
        return self.t[self.i].lower() if self.i < len(self.t) else None

    def take(self):
        tok = self.t[self.i]
        self.i += 1
        return tok

    def parse(self):
        node = self.or_()
        if self.peek() is not None:
            raise ValueError(f"token inesperado '{self.t[self.i]}' / unexpected token '{self.t[self.i]}'")
        return node

    def or_(self):
        node = self.and_()
        while self.peek() == "or":
            self.take()
            node = ("or", node, self.and_())
        return node

    def and_(self):
        node = self.not_()
        while self.peek() == "and":
            self.take()
            node = ("and", node, self.not_())
        return node

    def not_(self):
        if self.peek() == "not":
            self.take()
            return ("not", self.not_())
        return self.cmp()

    def cmp(self):
        start = self.i
        left = self.sum()
        if self.peek() in _CMP:
            op = self.take()
            right = self.sum()
            node = ("cmp", op, left, right, " ".join(self.t[start:self.i]))
            self.comparisons.append(node)
            return node
        return left

    def sum(self):
        node = self.prod()
        while self.peek() in ("+", "-"):
            node = ("arith", self.take(), node, self.prod())
        return node

    def prod(self):
        node = self.unary()
        while self.peek() in ("*", "/"):
            node = ("arith", self.take(), node, self.unary())
        return node

    def unary(self):
        if self.peek() == "-":
            self.take()
            return ("neg", self.unary())
        return self.atom()

    def atom(self):
        tok = self.peek()
        if tok is None:
            raise ValueError("expressão incompleta / incomplete expression")
        if tok == "(":
            self.take()
            node = self.or_()
            if self.peek() != ")":
                raise ValueError("faltou ')' / missing ')'")
            self.take()
            return node
        tok = self.take()
        if tok[0].isdigit():
            return ("num", float(tok[:-1]) / 100 if tok.endswith("%") else float(tok))
        return ("name", tok.lower())


def names(node) -> set[str]:
    if node[0] == "name":
        return {node[1]}
    if node[0] == "num":
        return set()
    return set().union(*(names(c) for c in node[1:] if isinstance(c, tuple)))


def evaluate(node, m: dict, policy: str = "exclude"):
    """Evaluate a parsed tree. Missing data raises Missing under policy 'exclude'.

    Under 'fail' a comparison with missing inputs is unknown (None) and unknowns
    propagate with three-valued logic (so `not` never turns missing into a pass
    and `a or b` still passes when b holds); the caller treats a final unknown
    as False. and/or never short-circuit, so the outcome does not depend on
    operand order.
    """
    kind = node[0]
    if kind == "num":
        return node[1]
    if kind == "name":
        v = m.get(node[1])
        if v is None:
            raise Missing(node[1])
        return v
    if kind == "neg":
        return -evaluate(node[1], m, policy)
    if kind == "arith":
        a, b = evaluate(node[2], m, policy), evaluate(node[3], m, policy)
        if node[1] == "/" and b == 0:
            raise Missing("/0")
        return _ARITH[node[1]](a, b)
    if kind == "cmp":
        try:
            return _CMP[node[1]](evaluate(node[2], m, policy), evaluate(node[3], m, policy))
        except Missing:
            if policy == "fail":
                return None
            raise
    if kind == "not":
        v = evaluate(node[1], m, policy)
        return None if v is None else not v
    if kind in ("and", "or"):
        left, right = evaluate(node[1], m, policy), evaluate(node[2], m, policy)
        if kind == "and":
            if left is False or right is False:
                return False
            return None if left is None or right is None else bool(left and right)
        if left or right:
            return True
        return None if left is None or right is None else False
    raise ValueError(kind)


def run(expr: str, year: int, policy: str = "exclude", sort: str | None = None, limit: int = 300) -> dict:
    p = Parser(tokenize(expr))
    tree = p.parse()
    universe = store.rows("SELECT cd_cvm, name, metrics_json, available_at FROM screen_metric WHERE year=?", (year,))
    companies = [{**u, "m": json.loads(u["metrics_json"])} for u in universe]
    known = set().union(*(c["m"].keys() for c in companies)) if companies else set()
    unknown = names(tree) - known
    if companies and unknown:
        raise ValueError(f"métrica desconhecida: {', '.join(sorted(unknown))}. Disponíveis: {', '.join(sorted(known))} / unknown metric: {', '.join(sorted(unknown))}. Available: {', '.join(sorted(known))}")
    coverage = []
    for node in p.comparisons:
        need = names(node)
        have = sum(1 for c in companies if all(c["m"].get(n) is not None for n in need))
        coverage.append({"criterion": node[4], "available": have, "total": len(companies)})
    results, excluded = [], 0
    for c in companies:
        try:
            ok = evaluate(tree, c["m"], policy)
        except Missing:
            if policy == "exclude":
                excluded += 1
                continue
            ok = False
        if ok:  # None (unknown under 'fail') is falsy
            results.append({"cd_cvm": c["cd_cvm"], "name": c["name"], "available_at": c["available_at"], **c["m"]})
    if sort:
        # "roe" sorts ascending, "-roe" descending; missing values always last.
        key = sort.lstrip("-")
        sign = -1 if sort.startswith("-") else 1
        results.sort(key=lambda r: (r.get(key) is None, sign * (r.get(key) or 0)))
    shown = results[:limit]
    # Tickers of each company (the list handle of EQS drags them; docs/pbquant-lists.md): the main one first.
    listed = tickers_by_cvm()
    for r in shown:
        ts = listed.get(str(r["cd_cvm"]), [])
        r["ticker"], r["tickers"] = (ts[0] if ts else None), ts
    return {"year": year, "expr": expr, "policy": policy, "universe": len(companies), "excluded_missing": excluded,
            "matches": len(results), "coverage": coverage, "results": shown,
            "metrics": sorted(known)}


def _ticker_rank(ticker: str) -> tuple:
    """Which ticker stands for a company: units (11) first, then preferred (4), common (3), the rest; then by name."""
    m = re.search(r"(\d+)$", ticker)
    order = {"11": 0, "4": 1, "3": 2}.get(m.group(1) if m else "", 3)
    return (order, ticker)


def tickers_by_cvm() -> dict[str, list[str]]:
    """{cd_cvm: [tickers, main one first]} from the security table (empty when it has no CVM codes yet)."""
    out: dict[str, list[str]] = {}
    try:
        rows = store.rows("SELECT ticker, cd_cvm FROM security WHERE cd_cvm IS NOT NULL AND cd_cvm != ''")
    except Exception:  # noqa: BLE001 - an old database without the column: no tickers, the screen still works
        return out
    for r in rows:
        tk = str(r.get("ticker") or "")
        if tk and tk not in out.setdefault(str(r["cd_cvm"]), []):
            out[str(r["cd_cvm"])].append(tk)
    return {k: sorted(v, key=_ticker_rank) for k, v in out.items()}
