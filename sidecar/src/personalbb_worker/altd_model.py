"""ALTD model: pure math for ALTD and PersonalBB Second Measure (docs/altd.md sections 2 and 3).

Stdlib only, no I/O and no worker imports, so every ALTD package (altd_truth, spend, altd_capture, altd, smfeeds,
secondmeasure) can use it and its tests need no database.

Series model. A series is {"freq": F, "kind": K, "points": [[end_date, value], ...]} with ISO dates:
- freq D is one day; W the seven days ending on end_date; M the calendar month that contains end_date (the contract
  dates it on the month's last day; a first-of-month date, as FRED and SGS publish it, or "YYYY-MM" reads as the
  same month); Q the calendar quarter that contains end_date (same rule); P an explicit period, points [end_date,
  value, start_date], both ends included. Fiscal quarters that do not end on calendar quarter ends are P points.
- A point covers only the days of its own period, never more: a gap between points stays a gap.
- kind says how days combine. flow (sales, pageviews, installs) is additive: a point's value is spread evenly over its
  days, and a period's value is the raw sum over its covered days, never scaled up. level, stock, rank, index and
  growth are combined by a day-weighted mean. A rank's growth is inverted (rank a year earlier / rank now - 1) so
  that a rising popularity is positive; growth is already a growth rate and is never re-differenced.
- Values are floats or None (missing, never 0); NaN and infinities count as missing. Overlapping points are bad
  input: the point with the later end date keeps the shared days.
- Year-over-year comparisons of days and weeks use a 364-day lag (52 weeks), so weekdays line up.

Implementation: a series becomes a dense per-day array over day ordinals with prefix sums and prefix counts of the
covered days (_Daily), built once in O(days); a window's sum, mean, coverage or last covered day is then O(1), so ten
years of daily data take milliseconds per call.

Errors: ValueError for bad input (unknown freq or kind, malformed point, date or parameter, start after end), with
bilingual messages "texto em português / English text".
"""

import math
from datetime import date

KINDS = ("flow", "level", "stock", "rank", "index", "growth")
FREQS = ("D", "W", "M", "Q", "P")
YEAR_LAG = 364       # days: 52 weeks, so a day is compared with the same weekday a year earlier
OLS_MIN = 8          # adjust: earlier (reported, raw) pairs needed before an OLS fit is used
AUTO_MIN_R2 = 0.3    # adjust "auto": the OLS fit needs b > 0 and at least this R²
TIE = 1e-12          # kpi_stats: a change (or a gap to the consensus) this small is a tie
MAX_DAYS = 120_000   # about 330 years; a longer day range is bad input (it would allocate huge arrays)
_RESAMPLE_ORDER = {"D": 0, "W": 1, "M": 2, "Q": 3}


# ---------------------------------------------------------------- dates and inputs

def _ord(d) -> int:
    """Day ordinal of an ISO date string (its first 10 characters are read) or of a date."""
    if isinstance(d, date):
        return d.toordinal()
    if isinstance(d, str):
        try:
            return date.fromisoformat(d[:10]).toordinal()
        except ValueError:
            pass
    raise ValueError(f"data inválida (AAAA-MM-DD) / invalid date (YYYY-MM-DD): {d!r}")


def _iso(o: int) -> str:
    return date.fromordinal(o).isoformat()


def _month_index(o: int) -> int:
    d = date.fromordinal(o)
    return d.year * 12 + d.month - 1


def _month_span(mi: int) -> tuple[int, int]:
    """First and last day (ordinals) of month index year * 12 + month - 1."""
    y, m = divmod(mi, 12)
    ny, nm = divmod(mi + 1, 12)
    return date(y, m + 1, 1).toordinal(), date(ny, nm + 1, 1).toordinal() - 1


def _quarter_index(o: int) -> int:
    d = date.fromordinal(o)
    return d.year * 4 + (d.month - 1) // 3


def _quarter_span(qi: int) -> tuple[int, int]:
    """First and last day (ordinals) of calendar quarter index year * 4 + quarter - 1."""
    y, q = divmod(qi, 4)
    ny, nq = divmod(qi + 1, 4)
    return date(y, 3 * q + 1, 1).toordinal(), date(ny, 3 * nq + 1, 1).toordinal() - 1


def _week_end(o: int) -> int:
    """The Sunday on or after day o (ordinal 1, 0001-01-01, is a Monday)."""
    return o + 6 - (o - 1) % 7


def _window(start, end) -> tuple[int, int]:
    a, b = _ord(start), _ord(end)
    if a > b:
        raise ValueError(f"início depois do fim / start after end: {start!r} > {end!r}")
    if b - a > MAX_DAYS:
        raise ValueError(f"intervalo longo demais / date range too long: {start!r} .. {end!r}")
    return a, b


def _check(freq, kind) -> None:
    if freq not in FREQS:
        raise ValueError(f"frequência desconhecida / unknown frequency: {freq!r} (D, W, M, Q, P)")
    if kind not in KINDS:
        raise ValueError(f"tipo de série desconhecido / unknown series kind: {kind!r} ({', '.join(KINDS)})")


def _num(v) -> float | None:
    """float, or None for a missing value (None, NaN, ±inf)."""
    if v is None:
        return None
    try:
        f = float(v)
    except (TypeError, ValueError):
        raise ValueError(f"valor inválido / invalid value: {v!r}") from None
    return f if math.isfinite(f) else None


def _int(v, name: str, low: int) -> int:
    """A whole number >= low (an int, an integral float or a numeric string such as a query parameter)."""
    try:
        f = float(v)
    except (TypeError, ValueError):
        f = math.nan
    if not f.is_integer() or f < low:
        raise ValueError(f"{name} deve ser um inteiro >= {low} / {name} must be an integer >= {low}: {v!r}")
    return int(f)


def _point(p) -> None:
    if not isinstance(p, (list, tuple)) or len(p) < 2:
        raise ValueError(f"ponto inválido (esperado [data, valor]) / invalid point (expected [date, value]): {p!r}")


def _spans(points: list, freq: str) -> list[tuple[int, int, float | None]]:
    """[(first day, last day, value)] of each point in input order (day ordinals, both ends included)."""
    out = []
    for p in points:
        _point(p)
        e = _ord(month_end(p[0]) if freq == "M" and isinstance(p[0], str) and len(p[0]) == 7 else p[0])
        if freq == "D":
            s = e
        elif freq == "W":
            s = e - 6
        elif freq == "M":
            s, e = _month_span(_month_index(e))
        elif freq == "Q":
            s, e = _quarter_span(_quarter_index(e))
        else:
            if len(p) < 3 or p[2] is None:
                raise ValueError(f"ponto P sem data inicial / P point without a start date: {p!r}")
            s = _ord(p[2])
            if s > e:
                raise ValueError(f"ponto P com início depois do fim / P point starts after it ends: {p!r}")
            if e - s > MAX_DAYS:
                raise ValueError(f"período longo demais / period too long: {p!r}")
        out.append((s, e, _num(p[1])))
    return out


def _flat(xs) -> bool:
    return max(xs) == min(xs)


def _mean_sd(xs: list[float]) -> tuple[float, float] | None:
    """Mean and sample standard deviation (n - 1) of at least 2 values (exactly 0 for a constant list)."""
    n = len(xs)
    if n < 2:
        return None
    if _flat(xs):
        return xs[0], 0.0
    m = math.fsum(xs) / n
    return m, math.sqrt(math.fsum((x - m) ** 2 for x in xs) / (n - 1))


def _growth(now: float | None, then: float | None, kind: str) -> float | None:
    """now / then - 1 when both are > 0; inverted (then / now - 1) for ranks, where lower is better."""
    if now is None or then is None or now <= 0 or then <= 0:
        return None
    return then / now - 1 if kind == "rank" else now / then - 1


# ---------------------------------------------------------------- per-day representation

class _Daily:
    """A series as per-day values over [lo, hi] (day ordinals) with prefix sums, prefix counts of the covered days and
    the last covered day at or before each day. A flow point's value is spread evenly over its days; other kinds
    repeat the point's value on each of its days. Points are laid down by end date, so the later one keeps the days
    it shares with an earlier one. Missing values cover nothing."""

    __slots__ = ("flow", "lo", "hi", "val", "cs", "cn", "last")

    def __init__(self, spans, kind: str):
        self.flow = kind == "flow"
        self.lo = self.hi = None
        self.val, self.cs, self.cn, self.last = [], [0.0], [0], []
        items = sorted((sp for sp in spans if sp[2] is not None), key=lambda sp: sp[1])
        if not items:
            return
        lo, hi = min(sp[0] for sp in items), items[-1][1]
        if hi - lo > MAX_DAYS:
            raise ValueError("intervalo de datas longo demais / date range too long")
        val: list[float | None] = [None] * (hi - lo + 1)
        for s, e, v in items:
            n = e - s + 1
            val[s - lo:e - lo + 1] = [v / n if self.flow else v] * n
        cs, cn, last = [0.0] * (len(val) + 1), [0] * (len(val) + 1), [None] * len(val)
        tot, cnt, lc = 0.0, 0, None
        for k, x in enumerate(val):
            if x is not None:
                tot += x
                cnt += 1
                lc = lo + k
            cs[k + 1], cn[k + 1], last[k] = tot, cnt, lc
        self.lo, self.hi, self.val, self.cs, self.cn, self.last = lo, hi, val, cs, cn, last

    def _clip(self, a: int, b: int) -> tuple[int, int] | None:
        if self.lo is None:
            return None
        a, b = max(a, self.lo), min(b, self.hi)
        return (a, b) if a <= b else None

    def count(self, a: int, b: int) -> int:
        """Covered days in [a, b]."""
        c = self._clip(a, b)
        return 0 if c is None else self.cn[c[1] - self.lo + 1] - self.cn[c[0] - self.lo]

    def value(self, a: int, b: int) -> float | None:
        """Raw sum (flow) or mean (other kinds) over the covered days of [a, b]; None when no day is covered."""
        c = self._clip(a, b)
        if c is None:
            return None
        n = self.cn[c[1] - self.lo + 1] - self.cn[c[0] - self.lo]
        if not n:
            return None
        t = self.cs[c[1] - self.lo + 1] - self.cs[c[0] - self.lo]
        return t if self.flow else t / n

    def through(self, a: int, b: int) -> int | None:
        """The last covered day in [a, b]."""
        c = self._clip(a, b)
        if c is None:
            return None
        lc = self.last[c[1] - self.lo]
        return lc if lc is not None and lc >= a else None

    def period(self, a: int, b: int) -> dict:
        n, t = self.count(a, b), self.through(a, b)
        return {"value": self.value(a, b), "coverage": n / (b - a + 1), "days": n,
                "through": None if t is None else _iso(t)}

    def enough(self, a: int, b: int, kind: str) -> bool:
        """A window is complete enough to compare: every day for a flow, at least half of the days otherwise."""
        n = self.count(a, b)
        return n == b - a + 1 if kind == "flow" else n > 0 and 2 * n >= b - a + 1


def _daily(points, freq: str, kind: str) -> _Daily:
    return _Daily(_spans(list(points or ()), freq), kind)


# ---------------------------------------------------------------- series alignment

def month_end(ym: str) -> str:
    """Last day of the month "YYYY-MM" (a full ISO date also works): "2026-02" -> "2026-02-28"."""
    if not isinstance(ym, str) or len(ym) < 7:
        raise ValueError(f"mês inválido (AAAA-MM) / invalid month (YYYY-MM): {ym!r}")
    if len(ym) > 7:
        _ord(ym)
    try:
        first = date.fromisoformat(ym[:7] + "-01")
    except ValueError:
        raise ValueError(f"mês inválido (AAAA-MM) / invalid month (YYYY-MM): {ym!r}") from None
    return _iso(_month_span(first.year * 12 + first.month - 1)[1])


def daily_expand(points, freq: str, kind: str) -> dict[str, float]:
    """{day: value} over every covered day: a flow point's value divided by the number of days it covers, any other
    kind's value repeated on each day. P points use their own start; missing values cover no day."""
    _check(freq, kind)
    dl = _daily(points, freq, kind)
    if dl.lo is None:
        return {}
    return {_iso(dl.lo + k): x for k, x in enumerate(dl.val) if x is not None}


def period_value(points, freq: str, kind: str, start: str, end: str) -> dict:
    """The series over the days start..end (both included):
    {"value", "coverage", "days", "through"}. value: flow = raw sum over the covered days (never extrapolated: a
    half-covered month gives half a month); other kinds = mean over the covered days (day-weighted mean); None when no
    day is covered. coverage = covered days / days in [start, end]; days = number of covered days; through = the last
    covered day (ISO) or None."""
    _check(freq, kind)
    a, b = _window(start, end)
    return _daily(points, freq, kind).period(a, b)


def align(points, freq: str, kind: str, periods: list[dict]) -> list[dict]:
    """period_value over each period {"label", "start", "end", ...} (fiscal quarters of any length, 98-day quarters
    of 53-week years included): [{"label", "start", "end", "value", "coverage", "through"}], one per period, in
    order. The series is expanded once, so many periods cost little."""
    _check(freq, kind)
    dl = _daily(points, freq, kind)
    out = []
    for p in periods or ():
        if not isinstance(p, dict) or p.get("start") is None or p.get("end") is None:
            raise ValueError(f"período sem início/fim / period without start/end: {p!r}")
        r = dl.period(*_window(p["start"], p["end"]))
        out.append({"label": p.get("label"), "start": p["start"], "end": p["end"], "value": r["value"],
                    "coverage": r["coverage"], "through": r["through"]})
    return out


# ---------------------------------------------------------------- growth

def yoy(values: list, lag: int, kind: str = "flow") -> list:
    """Growth by index: values[i] / values[i - lag] - 1 when both are > 0, else None (also for i < lag). kind "rank":
    values[i - lag] / values[i] - 1 (a better, lower rank is positive growth). kind "growth": the values unchanged
    (already growth; NaN becomes None). Same length as values."""
    if kind not in KINDS:
        raise ValueError(f"tipo de série desconhecido / unknown series kind: {kind!r} ({', '.join(KINDS)})")
    lag = _int(lag, "lag", 1)
    vals = [_num(v) for v in values]
    if kind == "growth":
        return vals
    return [None if i < lag else _growth(vals[i], vals[i - lag], kind) for i in range(len(vals))]


def yoy_points(points, freq: str, kind: str, window_days: int = 7) -> list[list]:
    """Year-over-year growth of each point, as a series of kind "growth" with the same dates (and P starts):
    [[end_date, growth | None], ...] ([end_date, growth | None, start_date] for P), one row per input point.

    - D: the trailing window of window_days days ending on the point (sum for a flow, mean otherwise) vs the same
      window 364 days earlier (same weekdays). None when either window is incomplete: every day present for a flow,
      at least half of the days for the other kinds.
    - W and P: the point's value vs the series over its own days shifted 364 days back (same completeness rule as
      D), not vs a point dated exactly 364 days earlier: weekly points dated irregularly (store counts dated by
      each run's finish, a day or two apart from year to year) still meet their year-earlier days.
    - M: vs the same month a year earlier. Q: vs four quarters earlier.
    - rank is inverted (rank a year earlier / rank now - 1); growth points are returned unchanged.
    A growth needs both values > 0."""
    _check(freq, kind)
    pts = list(points or ())
    spans = _spans(pts, freq)

    def row(p, g):
        return [p[0], g, p[2]] if freq == "P" else [p[0], g]

    if kind == "growth":
        return [row(p, v) for p, (_, _, v) in zip(pts, spans)]
    if freq in ("D", "W", "P"):
        dl = _Daily(spans, kind)
        w = _int(window_days, "window_days", 1)
        out = []
        for p, (s, e, v) in zip(pts, spans):
            if freq == "D":                   # the trailing window replaces the single day
                s = e - w + 1
                v = dl.value(s, e) if dl.enough(s, e, kind) else None
            prior = dl.value(s - YEAR_LAG, e - YEAR_LAG) if dl.enough(s - YEAR_LAG, e - YEAR_LAG, kind) else None
            out.append(row(p, _growth(v, prior, kind)))
        return out
    if freq == "M":
        key, back = _month_index, 12
    else:
        key, back = _quarter_index, 4
    by = {key(e): v for _, e, v in spans}
    return [row(p, _growth(v, by.get(key(e) - back), kind)) for p, (_, e, v) in zip(pts, spans)]


def _periods(freq: str, lo: int, hi: int):
    """(first day, last day) of each target period of freq that meets [lo, hi]."""
    if freq == "W":
        e = _week_end(lo)
        while e - 6 <= hi:
            yield e - 6, e
            e += 7
    elif freq == "M":
        for mi in range(_month_index(lo), _month_index(hi) + 1):
            yield _month_span(mi)
    else:
        for qi in range(_quarter_index(lo), _quarter_index(hi) + 1):
            yield _quarter_span(qi)


def resample(points, freq_from: str, kind: str, freq_to: str, min_coverage: float = 0.9) -> list[list]:
    """Convert to a coarser frequency: D -> W (weeks ending on Sunday), D/W -> M (dated on the month's last day),
    D/W/M -> Q (calendar quarter ends); P points can go to W, M or Q too. Days are split exactly (a weekly flow point
    across a month end gives each month its days' share). A target period is emitted only when at least min_coverage
    of its days are covered, with the raw sum of the covered days for a flow (never scaled up) and the day-weighted
    mean otherwise. The same frequency returns the points unchanged; a finer target is a ValueError.
    -> [[period_end, value], ...]"""
    _check(freq_from, kind)
    if freq_to not in _RESAMPLE_ORDER:
        raise ValueError(f"frequência de destino inválida / invalid target frequency: {freq_to!r} (W, M, Q)")
    mc = _num(min_coverage)
    if mc is None or not 0 <= mc <= 1:
        raise ValueError(f"min_coverage deve estar entre 0 e 1 / min_coverage must be in [0, 1]: {min_coverage!r}")
    pts = list(points or ())
    if freq_to == freq_from:
        for p in pts:
            _point(p)
        return [list(p) for p in pts]
    if freq_to == "D" or (freq_from != "P" and _RESAMPLE_ORDER[freq_to] < _RESAMPLE_ORDER[freq_from]):
        raise ValueError(f"não reamostra para frequência mais fina / cannot resample to a finer frequency: "
                         f"{freq_from} -> {freq_to}")
    dl = _Daily(_spans(pts, freq_from), kind)
    if dl.lo is None:
        return []
    out = []
    for a, b in _periods(freq_to, dl.lo, dl.hi):
        n = dl.count(a, b)
        if n and n >= mc * (b - a + 1) - 1e-9:
            out.append([_iso(b), dl.value(a, b)])
    return out


def rebase(points, base: float = 100.0) -> list[list]:
    """Each value divided by the first non-missing, non-zero value, times base (that point becomes base). Missing
    values stay None; a P point keeps its start. No usable base value -> every value None."""
    base_f = _num(base)
    if base_f is None:
        raise ValueError(f"base inválida / invalid base: {base!r}")
    pts = list(points or ())
    for p in pts:
        _point(p)
    vals = [_num(p[1]) for p in pts]
    first = next((v for v in vals if v is not None and v != 0), None)
    return [[p[0], None if v is None or first is None else v / first * base_f, *p[2:]] for p, v in zip(pts, vals)]


def chain_growth(*growths) -> float | None:
    """(1 + g1)(1 + g2)... - 1, e.g. store-count y/y chained with category spend y/y. Any None -> None; no growth at
    all -> None. A single list or tuple argument is read as the growths."""
    if len(growths) == 1 and isinstance(growths[0], (list, tuple)):
        growths = tuple(growths[0])
    if not growths:
        return None
    prod = 1.0
    for g in growths:
        g = _num(g)
        if g is None:
            return None
        prod *= 1.0 + g
    return prod - 1.0


def composite(parts: list[tuple[float | None, float]]) -> float | None:
    """Weighted mean of the available parts [(value | None, weight >= 0), ...]: missing values drop out and the
    remaining weights are renormalised. None when no part with a positive weight has a value."""
    num = den = 0.0
    for part in parts or ():
        if not isinstance(part, (list, tuple)) or len(part) != 2:
            raise ValueError(f"parte inválida (esperado (valor, peso)) / invalid part (expected (value, weight)): "
                             f"{part!r}")
        v, w = _num(part[0]), _num(part[1])
        if w is None or w < 0:
            raise ValueError(f"peso inválido / invalid weight: {part[1]!r}")
        if v is None or w == 0:
            continue
        num += w * v
        den += w
    return num / den if den > 0 else None


# ---------------------------------------------------------------- statistics and estimate adjustment

def _pairs(xs, ys) -> list[tuple[float, float]]:
    if len(xs) != len(ys):
        raise ValueError(f"listas de tamanhos diferentes / lists of different lengths: {len(xs)} != {len(ys)}")
    out = []
    for x, y in zip(xs, ys):
        x, y = _num(x), _num(y)
        if x is not None and y is not None:
            out.append((x, y))
    return out


def _moments(pairs) -> tuple[float, float, float, float, float]:
    """Means of x and y and the centred sums Sxx, Syy, Sxy (two passes)."""
    n = len(pairs)
    mx = math.fsum(x for x, _ in pairs) / n
    my = math.fsum(y for _, y in pairs) / n
    sxx = math.fsum((x - mx) ** 2 for x, _ in pairs)
    syy = math.fsum((y - my) ** 2 for _, y in pairs)
    sxy = math.fsum((x - mx) * (y - my) for x, y in pairs)
    return mx, my, sxx, syy, sxy


def pearson(xs, ys) -> float | None:
    """Pearson correlation over the indices where both values exist; None below 3 pairs or when either side is
    constant."""
    pairs = _pairs(xs, ys)
    if len(pairs) < 3 or _flat([x for x, _ in pairs]) or _flat([y for _, y in pairs]):
        return None
    _, _, sxx, syy, sxy = _moments(pairs)
    return max(-1.0, min(1.0, sxy / math.sqrt(sxx * syy)))


def ols(xs, ys) -> dict | None:
    """Least squares ys = a + b * xs over the indices where both values exist:
    {"a", "b", "r2", "n", "se"} with se = the residual standard error sqrt(SSE / (n - 2)). None below 3 pairs or when
    xs is constant; r2 is None when ys is constant."""
    pairs = _pairs(xs, ys)
    n = len(pairs)
    if n < 3 or _flat([x for x, _ in pairs]):
        return None
    mx, my, sxx, syy, sxy = _moments(pairs)
    b = sxy / sxx
    a = my - b * mx
    sse = math.fsum((y - a - b * x) ** 2 for x, y in pairs)
    r2 = None if _flat([y for _, y in pairs]) else max(0.0, min(1.0, 1.0 - sse / syy))
    return {"a": a, "b": b, "r2": r2, "n": n, "se": math.sqrt(sse / (n - 2))}


class _Fit:
    """Running simple regression of y on x (Welford co-moments) over the pairs added so far, so that adjust refits
    after every period in O(1) instead of refitting all earlier pairs."""

    __slots__ = ("n", "mx", "my", "sxx", "syy", "sxy", "xs", "ys")

    def __init__(self):
        self.n, self.mx, self.my, self.sxx, self.syy, self.sxy = 0, 0.0, 0.0, 0.0, 0.0, 0.0
        self.xs: set[float] = set()   # distinct values (at most 2 kept): a constant side has no fit / no r2
        self.ys: set[float] = set()

    def add(self, x: float, y: float) -> None:
        self.n += 1
        dx, dy = x - self.mx, y - self.my
        self.mx += dx / self.n
        self.my += dy / self.n
        self.sxx += dx * (x - self.mx)
        self.syy += dy * (y - self.my)
        self.sxy += dx * (y - self.my)
        if len(self.xs) < 2:
            self.xs.add(x)
        if len(self.ys) < 2:
            self.ys.add(y)

    def fit(self) -> dict | None:
        if self.n < 3 or len(self.xs) < 2:
            return None
        b = self.sxy / self.sxx
        r2 = None if len(self.ys) < 2 else max(0.0, min(1.0, self.sxy * self.sxy / (self.sxx * self.syy)))
        return {"a": self.my - b * self.mx, "b": b, "r2": r2, "n": self.n}


def adjust(reported: list, raw: list, method: str = "auto", min_n: int = 4, window: int = 8) -> dict:
    """Bias-adjusted estimate of a reported KPI from a raw signal (both y/y decimals, one entry per fiscal period,
    oldest first), strictly out of sample: the estimate for index i uses only the pairs j < i where both reported_j
    and raw_j exist, so changing a later value never changes an earlier estimate.

    Method selection, per index:
    - "none": adj = raw.
    - "bias": adj = raw + mean(reported_j - raw_j) over the last `window` earlier pairs, when there are at least
      `min_n` earlier pairs; else raw ("none").
    - "ols": adj = a + b * raw with reported = a + b * raw fitted on all earlier pairs, when there are at least 8 of
      them and raw is not constant; else the "bias" rule (which itself falls back to "none").
    - "auto": "ols" when there are at least 8 earlier pairs and the fit has b > 0 and R² >= 0.3; else "bias" when
      there are at least `min_n` earlier pairs; else "none".
    A missing raw value gives adj None and method "none".

    -> {"adj": [...], "method": ["none" | "bias" | "ols", ...],
        "params": [{"a", "b", "r2", "n"} (ols) | {"bias", "n"} (bias) | None (none), ...]}"""
    if method not in ("none", "bias", "ols", "auto"):
        raise ValueError(f"método desconhecido / unknown method: {method!r} (none, bias, ols, auto)")
    if len(reported) != len(raw):
        raise ValueError(f"listas de tamanhos diferentes / lists of different lengths: {len(reported)} != {len(raw)}")
    min_n, window = _int(min_n, "min_n", 1), _int(window, "window", 1)
    rep, xs = [_num(v) for v in reported], [_num(v) for v in raw]
    acc, diffs = _Fit(), []
    adj, used, params = [], [], []
    for i, x in enumerate(xs):
        est, how, prm = x, "none", None
        if x is not None and method != "none":
            fit = acc.fit() if method in ("ols", "auto") and acc.n >= OLS_MIN else None
            if fit is not None and method == "auto" and not (
                    fit["b"] > 0 and fit["r2"] is not None and fit["r2"] >= AUTO_MIN_R2):
                fit = None
            if fit is not None:
                est, how, prm = fit["a"] + fit["b"] * x, "ols", fit
            elif len(diffs) >= min_n:
                last = diffs[-window:]
                bias = math.fsum(last) / len(last)
                est, how, prm = x + bias, "bias", {"bias": bias, "n": len(last)}
        adj.append(est)
        used.append(how)
        params.append(prm)
        if x is not None and rep[i] is not None:
            acc.add(x, rep[i])
            diffs.append(rep[i] - x)
    return {"adj": adj, "method": used, "params": params}


def kpi_stats(reported, est, consensus=None) -> dict:
    """How well an estimate tracked a reported KPI, over the indices where both exist (oldest first):
    n; corr (Pearson) and r2 = corr ** 2; mae; rmse; bias = mean(est - reported); direction_hit = share of
    consecutive observations of that paired sample where sign(Δest) == sign(Δreported), ties (a change of 0, within
    1e-12, on either side) excluded, with n_direction = the pairs counted.
    With consensus (same length): consensus_n = indices where reported, est and consensus all exist; consensus_hit =
    share of them where sign(est - consensus) == sign(reported - consensus), ties excluded; consensus_mae = mean
    |consensus - reported| over the same indices, to compare with mae. A statistic that cannot be computed is None,
    never 0 (counts are counts)."""
    if len(reported) != len(est) or (consensus is not None and len(consensus) != len(reported)):
        raise ValueError("listas de tamanhos diferentes / lists of different lengths")
    rep, es = [_num(v) for v in reported], [_num(v) for v in est]
    idx = [i for i in range(len(rep)) if rep[i] is not None and es[i] is not None]
    n = len(idx)
    errs = [es[i] - rep[i] for i in idx]
    corr = pearson([rep[i] for i in idx], [es[i] for i in idx])
    hits = dirs = 0
    for i, j in zip(idx, idx[1:]):
        dr, de = rep[j] - rep[i], es[j] - es[i]
        if abs(dr) <= TIE or abs(de) <= TIE:
            continue
        dirs += 1
        hits += (dr > 0) == (de > 0)
    out = {"n": n, "corr": corr, "r2": None if corr is None else corr * corr,
           "mae": math.fsum(abs(e) for e in errs) / n if n else None,
           "rmse": math.sqrt(math.fsum(e * e for e in errs) / n) if n else None,
           "bias": math.fsum(errs) / n if n else None,
           "direction_hit": hits / dirs if dirs else None, "n_direction": dirs}
    if consensus is not None:
        cons = [_num(v) for v in consensus]
        trip = [i for i in idx if cons[i] is not None]
        chits = cn = 0
        for i in trip:
            de, dr = es[i] - cons[i], rep[i] - cons[i]
            if abs(de) <= TIE or abs(dr) <= TIE:
                continue
            cn += 1
            chits += (de > 0) == (dr > 0)
        out["est_mae_cons"] = math.fsum(abs(es[i] - rep[i]) for i in trip) / len(trip) if trip else None
        out["consensus_n"] = len(trip)
        out["consensus_hit"] = chits / cn if cn else None
        out["consensus_mae"] = math.fsum(abs(cons[i] - rep[i]) for i in trip) / len(trip) if trip else None
    return out


# ---------------------------------------------------------------- quarter to date and inflections

def qtd(points, freq: str, kind: str, start: str, end: str, asof: str, lag_days: int = 364) -> dict:
    """Quarter to date of one signal for the quarter start..end, as of asof:
    - only points whose period ends on or before asof count (a point ending later was not known yet);
    - through = the last covered day in [start, min(asof, end)];
    - value = the series over start..through (raw sum for a flow, mean otherwise), ly = the same over the days
      lag_days earlier (364 keeps weekdays aligned; pass the calendar-year lag for monthly or quarterly points);
    - qtd_yoy = value / ly - 1 (inverted for rank; the value itself for growth), None when a window is not complete
      enough: every day for a flow, at least half of the days otherwise (the yoy_points rule);
    - coverage = days in start..through / days in start..end (0.0 before any data);
    - cumulative = {"dates": every day d of start..through, "yoy": the same ratio over start..d} (prefix sums).
    -> {"value", "ly", "qtd_yoy", "coverage", "through", "cumulative"}"""
    _check(freq, kind)
    a, b = _window(start, end)
    t = _ord(asof)
    lag = _int(lag_days, "lag_days", 1)
    dl = _Daily([sp for sp in _spans(list(points or ()), freq) if sp[1] <= t], kind)
    thr = dl.through(a, min(b, t))
    if thr is None:
        return {"value": None, "ly": None, "qtd_yoy": None, "coverage": 0.0, "through": None,
                "cumulative": {"dates": [], "yoy": []}}

    def ratio(d: int) -> float | None:
        if not dl.enough(a, d, kind):
            return None
        if kind == "growth":
            return dl.value(a, d)
        if not dl.enough(a - lag, d - lag, kind):
            return None
        return _growth(dl.value(a, d), dl.value(a - lag, d - lag), kind)

    days = range(a, thr + 1)
    cum = [ratio(d) for d in days]
    return {"value": dl.value(a, thr), "ly": dl.value(a - lag, thr - lag), "qtd_yoy": cum[-1],
            "coverage": (thr - a + 1) / (b - a + 1), "through": _iso(thr),
            "cumulative": {"dates": [_iso(d) for d in days], "yoy": cum}}


def same_days_yoy(points, freq: str, kind: str, start: str, end: str, lag_days: int = YEAR_LAG) -> dict:
    """Year-over-year growth of the days start..end, like for like: a day counts only when it is covered and the day
    lag_days earlier is covered too. A partly covered window (data published up to some day, a late start, a gap)
    is then compared with the same days a year earlier, never with a whole year-earlier window whose other days have
    another season (a missing December against a covered one). lag_days as for qtd: 364 keeps weekdays aligned; pass
    the calendar-year lag for monthly or quarterly points.
    - value / ly: the series over the days counted and over the same days lag_days earlier (raw sum for a flow, mean
      otherwise); growth: the mean of the window's own covered days (already growth: no year-earlier side, ly None);
    - yoy = value / ly - 1 (inverted for rank; the value itself for growth), None when no day counts;
    - coverage = days counted / days in start..end; days = days counted; through = the last day counted (ISO).
    -> {"value", "ly", "yoy", "coverage", "days", "through"}"""
    _check(freq, kind)
    a, b = _window(start, end)
    lag = _int(lag_days, "lag_days", 1)
    dl = _daily(points, freq, kind)
    cur = prior = 0.0
    n, last = 0, None
    if dl.lo is not None:
        for d in range(max(a, dl.lo), min(b, dl.hi) + 1):
            x = dl.val[d - dl.lo]
            if x is None:
                continue
            if kind != "growth":
                k = d - lag - dl.lo
                y = dl.val[k] if k >= 0 else None
                if y is None:
                    continue
                prior += y
            cur += x
            n += 1
            last = d
    if not n:
        return {"value": None, "ly": None, "yoy": None, "coverage": 0.0, "days": 0, "through": None}
    if kind == "growth":
        value = cur / n
        return {"value": value, "ly": None, "yoy": value, "coverage": n / (b - a + 1), "days": n,
                "through": _iso(last)}
    value, ly = (cur, prior) if dl.flow else (cur / n, prior / n)
    return {"value": value, "ly": ly, "yoy": _growth(value, ly, kind), "coverage": n / (b - a + 1), "days": n,
            "through": _iso(last)}


def inflections(dates: list[str], values: list, smooth: int = 3, k: float = 0.5) -> dict:
    """Turning points and momentum of a growth series (oldest first).

    - smooth[i] = trailing mean of values[i - smooth + 1 .. i] when all of them exist, else None (no look-ahead:
      changing a value never changes the smoothed values before it).
    - The slope of the smoothed line is its difference between consecutive available smoothed values; sd = their
      sample standard deviation. A turning point is where the slope changes sign (a plateau counts at its first
      day); it becomes a marker when the swing since the previous marker (the first smoothed value for the first
      marker) is >= k * sd. Markers alternate peak / trough: a later, more extreme turning point of the same type
      replaces the previous marker.
    - state: from the sign of the last slope: "accelerating" (> 0), "decelerating" (< 0), "stable" when
      |slope| < 0.1 * sd or when there is no slope (fewer than two smoothed values: slope None).
    - z = (last value - mean of the 12 values before it) / their sample standard deviation; None unless the last
      value and all 12 before it exist and they are not constant.
    -> {"smooth", "markers": [{"date", "type": "peak" | "trough", "value": smoothed value}], "state", "slope", "z"}"""
    if len(dates) != len(values):
        raise ValueError(f"listas de tamanhos diferentes / lists of different lengths: {len(dates)} != {len(values)}")
    w = _int(smooth, "smooth", 1)
    kk = _num(k)
    if kk is None or kk < 0:
        raise ValueError(f"k deve ser >= 0 / k must be >= 0: {k!r}")
    vals = [_num(v) for v in values]
    n = len(vals)
    sm: list[float | None] = [None] * n
    for i in range(w - 1, n):
        win = vals[i - w + 1:i + 1]
        if None not in win:
            sm[i] = math.fsum(win) / w
    valid = [(i, s) for i, s in enumerate(sm) if s is not None]
    diffs = [valid[j][1] - valid[j - 1][1] for j in range(1, len(valid))]
    msd = _mean_sd(diffs)
    sd = None if msd is None else msd[1]
    slope = diffs[-1] if diffs else None

    markers: list[tuple[int, str]] = []   # (position in valid, type)
    if sd is not None:
        thr = kk * sd
        last_sign, ext = 0, 0
        for j in range(1, len(valid)):
            d = valid[j][1] - valid[j - 1][1]
            sg = (d > 0) - (d < 0)
            if not sg:
                continue                       # a plateau keeps the turning point at its first day
            if last_sign and sg != last_sign:
                typ, v = ("peak" if last_sign > 0 else "trough"), valid[ext][1]
                if markers and markers[-1][1] == typ:
                    pv = valid[markers[-1][0]][1]
                    if (v > pv) if typ == "peak" else (v < pv):
                        markers[-1] = (ext, typ)
                elif abs(v - (valid[markers[-1][0]][1] if markers else valid[0][1])) >= thr:
                    markers.append((ext, typ))
            last_sign, ext = sg, j

    if slope is None or (sd is not None and abs(slope) < 0.1 * sd) or slope == 0:
        state = "stable"
    else:
        state = "accelerating" if slope > 0 else "decelerating"

    z = None
    if n >= 13 and vals[-1] is not None and None not in vals[-13:-1]:
        m, s12 = _mean_sd(vals[-13:-1])
        if s12 > 0:
            z = (vals[-1] - m) / s12
    return {"smooth": sm,
            "markers": [{"date": dates[valid[j][0]], "type": typ, "value": valid[j][1]} for j, typ in markers],
            "state": state, "slope": slope, "z": z}
