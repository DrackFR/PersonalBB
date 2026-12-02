"""Dates: ISO dates, relative dates (-90d, -6m, -1y, 0d) and date ranges."""

from __future__ import annotations

import re
from datetime import date, datetime, timedelta

from .errors import QueryError

_REL = re.compile(r"^([+-]?)(\d{1,5})([dwmyDWMY])$")
UNITS = {"d": "days", "w": "weeks", "m": "months", "y": "years"}


def add_months(d: date, n: int) -> date:
    y, m = divmod(d.month - 1 + n, 12)
    y, m = d.year + y, m + 1
    nxt = date(y + (m == 12), m % 12 + 1, 1)
    last = (nxt - timedelta(days=1)).day
    return date(y, m, min(d.day, last))


class RelDate:
    """A date relative to the day the request runs: RelDate(-90, "d") is 90 days ago."""

    __slots__ = ("n", "unit")

    def __init__(self, n: int, unit: str):
        unit = unit.lower()
        if unit not in UNITS:
            raise QueryError(f"unknown date unit {unit!r} (use d, w, m or y)")
        self.n, self.unit = int(n), unit

    def resolve(self, today: date | None = None) -> date:
        today = today or date.today()
        if self.unit == "d":
            return today + timedelta(days=self.n)
        if self.unit == "w":
            return today + timedelta(weeks=self.n)
        return add_months(today, self.n * (12 if self.unit == "y" else 1))

    def __neg__(self):
        return RelDate(-self.n, self.unit)

    def __eq__(self, other):
        return isinstance(other, RelDate) and (self.n, self.unit) == (other.n, other.unit)

    def __hash__(self):
        return hash((self.n, self.unit))

    def __repr__(self):
        return f"{self.n}{self.unit}"


def parse_date(value) -> date | RelDate:
    """'2024-01-31', '-90d', '-6m', '-1y', '0d', 'today', a date, a datetime or a RelDate."""
    if isinstance(value, RelDate):
        return value
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    if hasattr(value, "to_pydatetime"):  # pandas Timestamp
        return value.to_pydatetime().date()
    s = str(value).strip()
    if s.lower() in ("today", "now", "0"):
        return RelDate(0, "d")
    m = _REL.match(s)
    if m:
        n = int(m.group(2))
        return RelDate(-n if m.group(1) == "-" else n, m.group(3))
    if re.fullmatch(r"\d{4}-\d{2}-\d{2}", s):
        try:
            return date.fromisoformat(s)
        except ValueError:
            pass
    return _fail(value)


def _fail(value):
    raise QueryError(f"invalid date {value!r} (use YYYY-MM-DD or a relative date such as -90d, -6m, -1y, 0d)")


def resolve(value, today: date | None = None) -> date:
    d = parse_date(value)
    return d.resolve(today) if isinstance(d, RelDate) else d


class DateRange:
    """A closed date range for series items. Bounds are ISO dates or relative dates; resolved when the request
    runs, so a saved request keeps meaning "the last 90 days"."""

    __slots__ = ("start", "end")

    def __init__(self, start="-1y", end="0d"):
        self.start, self.end = parse_date(start), parse_date(end)

    def resolve(self, today: date | None = None) -> tuple[date, date]:
        s, e = resolve(self.start, today), resolve(self.end, today)
        if s > e:
            raise QueryError(f"range start {s} is after its end {e}")
        return s, e

    def __eq__(self, other):
        return isinstance(other, DateRange) and (self.start, self.end) == (other.start, other.end)

    def __hash__(self):
        return hash((self.start, self.end))

    def __repr__(self):
        return f"range({_fmt(self.start)}, {_fmt(self.end)})"


def _fmt(d) -> str:
    return repr(d) if isinstance(d, RelDate) else d.isoformat()


def as_range(value) -> DateRange:
    """A DateRange from a DateRange, a (start, end) pair, or a single start date (end = today)."""
    if isinstance(value, DateRange):
        return value
    if isinstance(value, (tuple, list)) and len(value) == 2:
        return DateRange(value[0], value[1])
    return DateRange(value, "0d")


def month_end(period: str) -> str:
    """'2026-11' -> '2026-11-30' (a monthly observation is dated by the last day of its month)."""
    y, m = int(period[:4]), int(period[5:7])
    return (date(y + (m == 12), m % 12 + 1, 1) - timedelta(days=1)).isoformat()


def period_key(d: str, per: str):
    """Bucket of an ISO date for resampling: W (ISO week), M, Q, Y; D keeps the date."""
    if per == "D":
        return d
    y, m = int(d[:4]), int(d[5:7])
    if per == "W":
        return tuple(date.fromisoformat(d[:10]).isocalendar()[:2])
    if per == "M":
        return y, m
    if per == "Q":
        return y, (m - 1) // 3
    return y
