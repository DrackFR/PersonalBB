"""CALC (ECWB): macro workbench — arithmetic and transformations over any SERIES id.

Grammar (case-insensitive, no eval):
    expr   := term (("+" | "-") term)*
    term   := unary (("*" | "/") unary)*
    unary  := "-" unary | power
    power  := atom ("^" unary)?
    atom   := NUMBER | SERIES_ID | NAME "(" expr ("," NUMBER)* ")" | "(" expr ")"
SERIES_ID is any id SERIES reads (SGS:432, FRED:DGS10, IPEA:…, IMF:…, PTAX:EUR, ECB:BRL).

Functions: YOY(x) % change vs one year earlier (same month/quarter, or ≈365 days for daily data);
MOM(x) % change vs the previous observation; DIFF(x[, n]); LAG(x[, n]); MA(x, n) moving average;
ACC(x, n) compounds n periodic % rates (12 monthly IPCA → 12-month IPCA); ANN(x[, n]) annualises a
periodic % rate (n periods per year, default by frequency); LOG(x); REBASE(x) = 100 at the first point.

Binary operations align the operands on common dates. When frequencies differ, the higher-frequency
series is first reduced to the lower one (last observation of each month/quarter/year, dated like SGS/FRED:
first day of the period), so "SGS:432 - SGS:13522" compares month-end Selic with monthly IPCA 12m.
"""

import math
import re
from concurrent.futures import ThreadPoolExecutor
from datetime import date, timedelta

from . import manifest, store
from .ecst import infer_freq, minus_year

FUNCS = {"YOY", "MOM", "DIFF", "LAG", "MA", "ACC", "ANN", "LOG", "REBASE"}
PER_YEAR = {"D": 252, "M": 12, "Q": 4, "A": 1}
# Ids exclude "-" so "SGS:432-SGS:13522" reads as a subtraction; "1,5" is a Brazilian decimal.
_TOKEN = re.compile(r"\s*(?:(?P<num>\d+(?:[.,]\d+)?)|(?P<id>[A-Za-z]+:[A-Za-z0-9_.]+)|(?P<name>[A-Za-z_][A-Za-z0-9_]*)|(?P<op>[-+*/^(),]))")


class Series:
    """Dated values (ISO date → float) with a frequency code."""

    def __init__(self, obs: dict[str, float], freq: str):
        self.obs = dict(sorted(obs.items()))
        self.freq = freq

    def items(self):
        return list(self.obs.items())


# ------------------------------------------------------------------ parsing

def tokenize(text: str) -> list[tuple[str, str]]:
    out, pos = [], 0
    text = text.strip()
    while pos < len(text):
        m = _TOKEN.match(text, pos)
        if not m or m.end() == pos:
            raise ValueError(f"expressão inválida perto de '{text[pos:pos + 12]}' / invalid expression near '{text[pos:pos + 12]}'")
        kind = m.lastgroup
        out.append((kind, m.group(kind)))
        pos = m.end()
    return out


class Parser:
    def __init__(self, text: str):
        self.toks = tokenize(text)
        self.i = 0

    def peek(self):
        return self.toks[self.i] if self.i < len(self.toks) else (None, None)

    def take(self, value=None):
        tok = self.peek()
        if tok[0] is None or (value is not None and tok[1] != value):
            raise ValueError(f"esperado '{value}' / expected '{value}'" if value else "expressão incompleta / incomplete expression")
        self.i += 1
        return tok

    def parse(self):
        node = self.expr()
        if self.i != len(self.toks):
            raise ValueError(f"sobra na expressão: '{self.peek()[1]}' / leftover in the expression: '{self.peek()[1]}'")
        return node

    def expr(self):
        node = self.term()
        while self.peek()[1] in ("+", "-"):
            op = self.take()[1]
            node = ("bin", op, node, self.term())
        return node

    def term(self):
        node = self.unary()
        while self.peek()[1] in ("*", "/"):
            op = self.take()[1]
            node = ("bin", op, node, self.unary())
        return node

    def unary(self):
        if self.peek()[1] == "-":
            self.take()
            return ("neg", self.unary())
        return self.power()

    def power(self):
        node = self.atom()
        if self.peek()[1] == "^":
            self.take()
            node = ("bin", "^", node, self.unary())
        return node

    def atom(self):
        kind, val = self.take()
        if kind == "num":
            return ("num", float(val.replace(",", ".")))
        if kind == "id":
            return ("series", val.upper())
        if kind == "name":
            name = val.upper()
            if name not in FUNCS:
                raise ValueError(f"função desconhecida: {name}. Use {', '.join(sorted(FUNCS))} / unknown function: {name}. Use {', '.join(sorted(FUNCS))}")
            self.take("(")
            arg = self.expr()
            extra = []
            while self.peek()[1] == ",":
                self.take()
                k, v = self.take()
                if k != "num":
                    raise ValueError(f"{name}: parâmetros extras devem ser números / {name}: extra parameters must be numbers")
                extra.append(float(v.replace(",", ".")))
            self.take(")")
            return ("call", name, arg, extra)
        if val == "(":
            node = self.expr()
            self.take(")")
            return node
        raise ValueError(f"inesperado: '{val}' / unexpected: '{val}'")


def series_ids(node) -> list[str]:
    if node[0] == "series":
        return [node[1]]
    if node[0] == "bin":
        return series_ids(node[2]) + series_ids(node[3])
    if node[0] in ("neg",):
        return series_ids(node[1])
    if node[0] == "call":
        return series_ids(node[2])
    return []


# ------------------------------------------------------------------ evaluation (pure)

RANK = {"D": 0, "M": 1, "Q": 2, "A": 3}


def period_start(d: str, freq: str) -> str:
    y, m = int(d[:4]), int(d[5:7])
    if freq == "M":
        return f"{y:04d}-{m:02d}-01"
    if freq == "Q":
        return f"{y:04d}-{(m - 1) // 3 * 3 + 1:02d}-01"
    if freq == "A":
        return f"{y:04d}-01-01"
    return d


def downsample(s: Series, freq: str) -> Series:
    """Last observation of each period, dated at the period's first day (SGS/FRED convention)."""
    if RANK.get(s.freq, 0) >= RANK[freq]:
        return s
    out = {}
    for d, v in s.items():
        out[period_start(d, freq)] = v
    return Series(out, freq)


def align(a: Series, b: Series) -> tuple[Series, Series]:
    target = max(a.freq, b.freq, key=lambda f: RANK.get(f, 0))
    a, b = downsample(a, target), downsample(b, target)
    if target != "D":  # monthly data dated mid-month by some sources (Ipeadata) still meet on the period start
        a = Series({period_start(d, target): v for d, v in a.items()}, target)
        b = Series({period_start(d, target): v for d, v in b.items()}, target)
    return a, b


def _binop(op: str, x: float, y: float) -> float | None:
    try:
        if op == "+":
            return x + y
        if op == "-":
            return x - y
        if op == "*":
            return x * y
        if op == "/":
            return x / y if y else None
        if op == "^":
            return x ** y
    except (OverflowError, ValueError, ZeroDivisionError):
        return None
    return None


def binary(op: str, a, b):
    if isinstance(a, float) and isinstance(b, float):
        return _binop(op, a, b)
    if isinstance(a, float):
        return Series({d: r for d, v in b.items() if (r := _binop(op, a, v)) is not None}, b.freq)
    if isinstance(b, float):
        return Series({d: r for d, v in a.items() if (r := _binop(op, v, b)) is not None}, a.freq)
    a, b = align(a, b)
    common = sorted(set(a.obs) & set(b.obs))
    return Series({d: r for d in common if (r := _binop(op, a.obs[d], b.obs[d])) is not None}, a.freq)


def _year_ago(items: list[tuple[str, float]], i: int, freq: str) -> float | None:
    d = items[i][0]
    if freq == "A":
        return items[i - 1][1] if i else None
    target = minus_year(d)
    lo = 0
    for j in range(i - 1, -1, -1):
        if items[j][0] <= target:
            lo = j
            break
    else:
        return None
    dj = items[lo][0]
    if freq in ("M", "Q"):
        return items[lo][1] if dj[:7] == target[:7] else None
    return items[lo][1] if (date.fromisoformat(target) - date.fromisoformat(dj)).days <= 7 else None


def call(name: str, x, extra: list[float]):
    if not isinstance(x, Series):
        raise ValueError(f"{name} precisa de uma série / {name} needs a series")
    it = x.items()
    n = int(extra[0]) if extra else None
    out: dict[str, float] = {}
    if name == "YOY":
        for i, (d, v) in enumerate(it):
            p = _year_ago(it, i, x.freq)
            if p:
                out[d] = (v / p - 1) * 100
    elif name == "MOM":
        out = {d: (v / it[i - 1][1] - 1) * 100 for i, (d, v) in enumerate(it) if i and it[i - 1][1]}
    elif name == "DIFF":
        k = n or 1
        out = {d: v - it[i - k][1] for i, (d, v) in enumerate(it) if i >= k}
    elif name == "LAG":
        k = n or 1
        out = {d: it[i - k][1] for i, (d, _) in enumerate(it) if i >= k}
    elif name == "MA":
        if not n or n < 1:
            raise ValueError("MA(x, n): informe n ≥ 1 / MA(x, n): provide n >= 1")
        out = {d: sum(v for _, v in it[i - n + 1:i + 1]) / n for i, (d, _) in enumerate(it) if i >= n - 1}
    elif name == "ACC":
        if not n or n < 1:
            raise ValueError("ACC(x, n): informe n ≥ 1 (ex.: ACC(SGS:433, 12)) / ACC(x, n): provide n >= 1 (e.g. ACC(SGS:433, 12))")
        out = {d: (math.prod(1 + v / 100 for _, v in it[i - n + 1:i + 1]) - 1) * 100 for i, (d, _) in enumerate(it) if i >= n - 1}
    elif name == "ANN":
        k = n or PER_YEAR.get(x.freq, 12)
        out = {d: ((1 + v / 100) ** k - 1) * 100 for d, v in it if v > -100}
    elif name == "LOG":
        out = {d: math.log(v) for d, v in it if v > 0}
    elif name == "REBASE":
        base = it[0][1] if it else None
        out = {d: v / base * 100 for d, v in it} if base else {}
    return Series(out, x.freq)


def evaluate(node, data: dict[str, Series]):
    kind = node[0]
    if kind == "num":
        return node[1]
    if kind == "series":
        return data[node[1]]
    if kind == "neg":
        v = evaluate(node[1], data)
        return -v if isinstance(v, float) else Series({d: -x for d, x in v.items()}, v.freq)
    if kind == "bin":
        return binary(node[1], evaluate(node[2], data), evaluate(node[3], data))
    if kind == "call":
        return call(node[1], evaluate(node[2], data), node[3])
    raise ValueError(kind)


# ------------------------------------------------------------------ handler

def h_calc(q):
    from .app import _series  # lazy: app imports this module

    text = (q.get("expr") or "").strip()
    if not text:
        raise ValueError("informe uma expressão, ex.: SGS:432 - SGS:13522 / enter an expression, e.g. SGS:432 - SGS:13522")
    years = max(1, min(int(q.get("years") or 10), 40))
    tree = Parser(text).parse()
    ids = list(dict.fromkeys(series_ids(tree)))
    if not ids:
        raise ValueError("a expressão precisa de ao menos uma série (ex.: SGS:433) / the expression needs at least one series (e.g. SGS:433)")
    if len(ids) > 8:
        raise ValueError("no máximo 8 séries por expressão / at most 8 series per expression")
    store.db()
    # Fetch one extra year so YOY/ACC/MA have history at the start of the window.
    with ThreadPoolExecutor(max_workers=4) as pool:
        fetched = dict(zip(ids, pool.map(lambda sid: _series(sid, years + 1), ids)))
    data, inputs = {}, []
    for sid, s in fetched.items():
        obs = {o["date"]: float(o["value"]) for o in s.get("obs", []) if o.get("value") is not None}
        if not obs:
            raise LookupError(f"{sid}: sem observações ({s.get('error') or 'fonte vazia'}) / {sid}: no observations ({s.get('error') or 'empty source'})")
        rows = [{"date": d, "value": v} for d, v in sorted(obs.items())]
        freq = s.get("freq") if s.get("freq") in RANK else infer_freq(rows)
        data[sid] = Series(obs, freq)
        inputs.append({"id": sid, "label": s.get("label"), "unit": s.get("unit"), "freq": freq, "source": s.get("source"),
                       "ingested_at": s.get("ingested_at"), "stale": s.get("stale", False), "error": s.get("error"),
                       "last": rows[-1],
                       # C12: what the formula read, for its execution manifest (manifest.py)
                       "rows": len(rows), "first": rows[0]["date"], "sha256": manifest.digest(rows)})
    result = evaluate(tree, data)
    if isinstance(result, float):
        raise ValueError("a expressão resulta num número, não numa série / the expression evaluates to a number, not a series")
    cutoff = (date.today() - timedelta(days=365 * years)).isoformat()
    obs = [{"date": d, "value": v} for d, v in result.items() if d >= cutoff and v is not None and math.isfinite(v)]
    if not obs:
        raise LookupError("resultado vazio: as séries não têm datas em comum no período / empty result: the series have no dates in common over the period")
    return {"expr": text, "years": years, "freq": result.freq, "obs": obs, "inputs": inputs,
            "ingested_at": min((i["ingested_at"] for i in inputs if i["ingested_at"]), default=None),
            "stale": any(i["stale"] for i in inputs), "sources": sorted({i["source"] for i in inputs if i["source"]})}


ROUTES_GET = [
    (r"^/api/calc$", h_calc),
]
