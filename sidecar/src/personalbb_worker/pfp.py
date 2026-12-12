"""PFP: point and figure chart of one security, from the same daily bars CHART and HP use (app.h_prices).

`build(bars, box, reversal, method)` is pure (no network, no database) and returns the columns
[{kind: "X"|"O", top, bottom, boxes, start, end}]; top and bottom are the prices of the highest and lowest filled box.

Box grid (every box has an integer level k):
  fixed      level price k × size
  percent    level price (1 + p/100)^k  (logarithmic boxes)
  tradicional  the price-range table TRADITIONAL (the box size changes with the price)
  atr        fixed size = ATR(14) of the window rounded to 1 / 2 / 2.5 / 5 × 10^n
A rise reaches the highest level at or below the price (floor); a fall reaches the lowest level at or above it (ceil).

Rules:
  start      at the first bar's level; the first column begins when the price moves one box away from it.
  continue   an X column rises while the high (the close with method "close") reaches a higher level.
  reverse    a new column needs a move of `reversal` boxes against the current one; the new O column runs from one box
             below the X top down to the level reached (and the mirror image for X).
  "hl"       high/low: the continuation is tested first; only a bar that does not continue may reverse.
"""

import math
from datetime import date, timedelta

from .net import now_iso

# (price below, box size): the usual traditional table (ChartSchool / StockCharts).
TRADITIONAL = ((0.25, 0.0625), (1.0, 0.125), (5.0, 0.25), (20.0, 0.5), (100.0, 1.0), (200.0, 2.0), (500.0, 4.0),
               (1000.0, 5.0), (25000.0, 50.0), (math.inf, 500.0))
PERIODS = {"1Y": 1, "2Y": 2, "5Y": 5}
METHODS = ("close", "hl")
MODES = ("auto", "atr", "traditional")
ATR_N = 14
MAX_LEVELS = 2000  # more boxes than this between low and high: the box is too small to draw
_EPS = 1e-9


class _Fixed:
    def __init__(self, size: float):
        self.size = size

    def price(self, k: int) -> float:
        return round(k * self.size, 10)

    def floor(self, p: float) -> int:
        return math.floor(p / self.size + _EPS)

    def ceil(self, p: float) -> int:
        return math.ceil(p / self.size - _EPS)


class _Percent:
    def __init__(self, pct: float):
        self.step = math.log1p(pct / 100)

    def price(self, k: int) -> float:
        return float(f"{math.exp(k * self.step):.10g}")

    def floor(self, p: float) -> int:
        return math.floor(math.log(p) / self.step + _EPS)

    def ceil(self, p: float) -> int:
        return math.ceil(math.log(p) / self.step - _EPS)


class _Traditional:
    """Levels of the price-range table, numbered from 0 at the first level (0.0625)."""

    def __init__(self):
        self.ranges = []  # (first level number, first price, size, last price)
        lo, k = 0.0, 0
        for hi, size in TRADITIONAL:
            first = lo if lo else size
            self.ranges.append((k, first, size, hi))
            if hi != math.inf:
                k += round((hi - first) / size)
            lo = hi

    def price(self, k: int) -> float:
        k0, p0, size, _ = next((r for r in reversed(self.ranges) if k >= r[0]), self.ranges[0])
        return p0 + (k - k0) * size

    def floor(self, p: float) -> int:
        k0, p0, size, _ = next((r for r in reversed(self.ranges) if p >= r[1] - _EPS), self.ranges[0])
        return k0 + math.floor((p - p0) / size + _EPS)

    def ceil(self, p: float) -> int:
        k = self.floor(p)
        return k if self.price(k) >= p - _EPS else k + 1


def _grid(box):
    """box: a number (fixed size), {"pct": p} or "traditional"."""
    if box == "traditional":
        return _Traditional()
    if isinstance(box, dict):
        return _Percent(float(box["pct"]))
    return _Fixed(float(box))


def _clean(bars: list[dict], method: str) -> list[tuple[str, float, float]]:
    """(date, high, low) of the usable bars; with "close", or without a high/low, both are the close."""
    out = []
    for b in bars:
        c = b.get("close")
        hi = lo = c
        if method == "hl" and b.get("high") and b.get("low"):
            hi, lo = b["high"], b["low"]
        if hi and lo and hi > 0 and lo > 0:
            out.append((b["date"], hi, lo))
    return out


def _columns(rows: list, grid, reversal: int) -> tuple[list[dict], list]:
    """Columns as level ranges {kind, top, bottom, start, end}, and the fills [(column, level, date)] in time order."""
    cols: list[dict] = []
    fills: list = []
    if not rows:
        return cols, fills
    base_lo, base_hi = grid.floor(rows[0][1]), grid.ceil(rows[0][2])

    def add(kind, bottom, top, day):
        cols.append({"kind": kind, "bottom": bottom, "top": top, "start": day, "end": day})
        order = range(bottom, top + 1) if kind == "X" else range(top, bottom - 1, -1)
        fills.extend((len(cols) - 1, k, day) for k in order)

    for day, high, low in rows[1:]:
        up, down = grid.floor(high), grid.ceil(low)
        if not cols:
            if up >= base_lo + 1:
                add("X", base_lo, up, day)
            elif down <= base_hi - 1:
                add("O", down, base_hi, day)
            continue
        c = cols[-1]
        if c["kind"] == "X":
            if up > c["top"]:
                fills.extend((len(cols) - 1, k, day) for k in range(c["top"] + 1, up + 1))
                c["top"], c["end"] = up, day
            elif down <= c["top"] - reversal:
                add("O", down, c["top"] - 1, day)
        elif down < c["bottom"]:
            fills.extend((len(cols) - 1, k, day) for k in range(c["bottom"] - 1, down - 1, -1))
            c["bottom"], c["end"] = down, day
        elif up >= c["bottom"] + reversal:
            add("X", c["bottom"] + 1, up, day)
    return cols, fills


def build(bars: list[dict], box, reversal: int = 3, method: str = "close") -> list[dict]:
    """The point and figure columns of `bars` [{date, high, low, close}] (oldest first). box: a number (fixed size),
    {"pct": p} (logarithmic boxes) or "traditional"."""
    grid = _grid(box)
    cols, _ = _columns(_clean(bars, method), grid, reversal)
    return _priced(cols, grid)


def _priced(cols: list[dict], grid) -> list[dict]:
    return [{"kind": c["kind"], "top": grid.price(c["top"]), "bottom": grid.price(c["bottom"]),
             "boxes": c["top"] - c["bottom"] + 1, "start": c["start"], "end": c["end"]} for c in cols]


def nice_step(x: float) -> float:
    """x rounded to the nearest 1 / 2 / 2.5 / 5 × 10^n (nearest on a log scale)."""
    e = math.floor(math.log10(x))
    steps = [m * 10.0 ** k for k in (e - 1, e, e + 1) for m in (1, 2, 2.5, 5)]
    return float(f"{min(steps, key=lambda s: abs(math.log(s / x))):.6g}")


def atr(bars: list[dict], n: int = ATR_N) -> float | None:
    """Wilder's ATR(n) at the last bar (close-to-close where a bar has no high/low)."""
    ranges, prev = [], None
    for b in bars:
        c = b.get("close")
        if not c:
            continue
        hi, lo = b.get("high") or c, b.get("low") or c
        if prev is not None:
            ranges.append(max(hi - lo, abs(hi - prev), abs(lo - prev)))
        prev = c
    if not ranges:
        return None
    value = sum(ranges[:n]) / len(ranges[:n])
    for r in ranges[n:]:
        value += (r - value) / n
    return value


def signals(cols: list[dict], fills: list) -> list[dict]:
    """Breakouts in time order, one per column and direction. Double top: an X column goes above the top of the
    previous X column (two columns back). Triple top: the two previous X columns have that same top. Bottoms mirror it
    with O columns. `cols` here are level ranges; the signal date is the day its box was filled."""
    out, done = [], set()
    for i, k, day in fills:
        if i < 2 or i in done:
            continue
        up = cols[i]["kind"] == "X"
        edge = "top" if up else "bottom"
        ref = cols[i - 2][edge]
        if not (k > ref if up else k < ref):
            continue
        done.add(i)
        triple = i >= 4 and cols[i - 4][edge] == ref
        kind = ("triple_top" if up else "triple_bottom") if triple else ("double_top" if up else "double_bottom")
        out.append({"type": kind, "direction": "up" if up else "down", "column": i, "level": k, "date": day})
    return out


def trend_lines(cols: list[dict]) -> list[dict]:
    """45° lines from the last major extreme. Bullish support starts one box under the lowest O column and rises one
    box per column; bearish resistance starts one box over the highest X column and falls one box per column. A major
    extreme is the lowest (highest) of the whole window; on ties the latest. `broken` is the first column that goes
    through the line."""
    out = []
    for kind, col_kind, edge, sign in (("bullish_support", "O", "bottom", 1), ("bearish_resistance", "X", "top", -1)):
        cands = [(c[edge] * sign, -i) for i, c in enumerate(cols) if c["kind"] == col_kind]
        if not cands:
            continue
        i = -min(cands)[1]
        level = cols[i][edge] - sign
        broken = next((j for j in range(i + 1, len(cols))
                       if (cols[j]["bottom"] <= level + (j - i) if sign > 0 else cols[j]["top"] >= level - (j - i))), None)
        out.append({"type": kind, "column": i, "level": level, "slope": sign, "broken": broken})
    return out


def objective(cols: list[dict], found: list[dict], grid, reversal: int) -> dict | None:
    """Vertical count from the last breakout column:
    up:   objective = level of its bottom box + boxes × reversal
    down: objective = level of its top box − boxes × reversal
    `boxes` is the column's height so far; the count is final once the column has reversed."""
    if not found:
        return None
    s = found[-1]
    c = cols[s["column"]]
    boxes = c["top"] - c["bottom"] + 1
    up = s["direction"] == "up"
    start = c["bottom"] if up else c["top"]
    level = start + boxes * reversal if up else start - boxes * reversal
    price = grid.price(level)
    a, b = ("fundo", "bottom") if up else ("topo", "top")
    sign = "+" if up else "−"
    valid = price > 0 and (not isinstance(grid, _Fixed) or level > 0)
    return {"direction": s["direction"], "column": s["column"], "boxes": boxes, "reversal": reversal,
            "from": grid.price(start), "level": level, "price": price if valid else None,
            "final": s["column"] < len(cols) - 1,
            "formula_pt": f"contagem vertical: {a} da coluna {sign} {boxes} caixas × {reversal}",
            "formula_en": f"vertical count: column {b} {sign} {boxes} boxes × {reversal}"}


def analyse(bars: list[dict], box, reversal: int = 3, method: str = "close") -> dict:
    """Columns plus signals, trend lines and the price objective; `level`s are box numbers, `levels` their prices."""
    grid = _grid(box)
    rows = _clean(bars, method)
    if rows:
        span = grid.floor(max(r[1] for r in rows)) - grid.floor(min(r[2] for r in rows))
        if span > MAX_LEVELS:
            raise ValueError(f"caixa pequena demais: {span} níveis (máximo {MAX_LEVELS}) / "
                             f"box too small: {span} levels (limit {MAX_LEVELS})")
    cols, fills = _columns(rows, grid, reversal)
    found = signals(cols, fills)
    lines = trend_lines(cols)
    target = objective(cols, found, grid, reversal)
    levels = []
    if cols:
        used = [c["bottom"] for c in cols] + [c["top"] for c in cols]
        lo, hi = min(used) - 1, max(used) + 1
        levels = [{"level": k, "price": grid.price(k)} for k in range(lo, hi + 1)]
    priced = [{**p, "bottom_level": c["bottom"], "top_level": c["top"]} for p, c in zip(_priced(cols, grid), cols)]
    return {"columns": priced, "levels": levels, "signals": [{**s, "price": grid.price(s["level"])} for s in found],
            "lines": [{**ln, "price": grid.price(ln["level"])} for ln in lines], "objective": target,
            "current": {**priced[-1], "column": len(priced) - 1} if priced else None}


# ------------------------------------------------------------------ route

def _number(q: dict, name: str, lo: float, hi: float) -> float:
    raw = str(q[name]).strip().replace(",", ".")
    try:
        x = float(raw)
    except ValueError:
        x = math.nan
    if not (math.isfinite(x) and lo <= x <= hi):
        raise ValueError(f"{name} inválido ({raw}): use um número de {lo:g} a {hi:g} / "
                         f"invalid {name} ({raw}): use a number from {lo:g} to {hi:g}")
    return x


def _choice(q: dict, name: str, allowed: tuple, default: str, upper: bool = False) -> str:
    raw = str(q.get(name) or "").strip()
    value = (raw.upper() if upper else raw.lower()) or default
    if value not in allowed:
        raise ValueError(f"{name} deve ser {', '.join(allowed)} / {name} must be {', '.join(allowed)}")
    return value


def params(q: dict) -> dict:
    """The validated query: box = auto|atr|traditional|<size>, pct = percentage box (excludes box), reversal, method,
    period."""
    pct = _number(q, "pct", 0.05, 50) if str(q.get("pct") or "").strip() else None
    raw = str(q.get("box") or "").strip().lower()
    if pct is not None and raw:
        raise ValueError("use box ou pct, não os dois / use box or pct, not both")
    size = None
    if pct is not None:
        mode = "percent"
    elif not raw or raw in MODES:
        mode = "atr" if raw in ("", "auto") else raw
    else:
        size, mode = _number(q, "box", 1e-8, 1e7), "fixed"
    rev = _number(q, "reversal", 1, 20) if str(q.get("reversal") or "").strip() else 3.0
    if rev != int(rev):
        raise ValueError("reversal deve ser um inteiro / reversal must be a whole number")
    return {"mode": mode, "size": size, "pct": pct, "reversal": int(rev),
            "method": _choice(q, "method", METHODS, "close"),
            "period": _choice(q, "period", tuple(PERIODS), "1Y", upper=True)}


def today_units(bars: list[dict]) -> list[dict]:
    """High, low and close in today's shares (US as-traded bars carry split_adj, see markets.prices)."""
    out = []
    for b in bars:
        k = b.get("split_adj") or 1.0
        out.append({"date": b["date"], **{f: b[f] / k if b.get(f) is not None else None
                                          for f in ("high", "low", "close")}})
    return out


def h_pfp(q, ticker):
    p = params(q)  # a bad parameter fails before any fetch
    from . import app  # lazy: app imports this module
    px = app.h_prices({"years": str(PERIODS[p["period"]])}, ticker)
    cut = (date.today() - timedelta(days=366 * PERIODS[p["period"]])).isoformat()
    raw = [b for b in px["bars"] if b.get("close") and b["close"] > 0 and b["date"] >= cut]
    if not raw:
        raise LookupError(f"{ticker.upper()}: sem preços no período / no prices in the period")
    bars = today_units(raw)
    atr_value = None
    if p["mode"] == "atr":
        atr_value = atr(bars)
        if not atr_value:
            raise LookupError("sem variação de preço para o ATR: informe a caixa / no price range for the ATR: give a box size")
        size = nice_step(atr_value)
        box = size
    elif p["mode"] == "fixed":
        box = size = p["size"]
    elif p["mode"] == "percent":
        box, size = {"pct": p["pct"]}, None
    else:
        box, size = "traditional", None
    out = analyse(bars, box, p["reversal"], p["method"])
    warnings = []
    if p["method"] == "hl" and any(not (b.get("high") and b.get("low")) for b in bars):
        warnings.append({"pt": "Há barras sem máxima/mínima: nelas vale o fechamento.",
                         "en": "Some bars have no high/low: the close is used for them."})
    sec = px.get("security") or {}
    return {"ticker": sec.get("ticker") or ticker.upper(), "name": sec.get("name"), "currency": sec.get("currency"),
            "period": p["period"], "method": p["method"], "reversal": p["reversal"],
            "box": {"mode": p["mode"], "size": size, "pct": p["pct"], "atr": atr_value},
            "bars": len(bars), "first_date": bars[0]["date"], "last_date": bars[-1]["date"], "last": bars[-1]["close"],
            **out, "warnings": warnings, "errors": px.get("errors") or [], "sources": px.get("sources") or [],
            "stale": bool(px.get("stale_reason")), "ingested_at": px.get("ingested_at"), "computed_at": now_iso()}


ROUTES_GET = [(r"^/api/pfp/([A-Za-z0-9._^=\-]+)$", h_pfp)]
