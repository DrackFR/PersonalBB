"""Brazilian national (ANBIMA-style) business-day calendar and DU/252 counting.

business_days and add_business_days run in Rust when the extension is built (native.py; sidecar/native/src/
calendar_br.rs, on date ordinals) for spans / steps long enough to pay for the call; the `_py` functions are the
reference. easter, holidays and is_business_day stay Python: one date is faster here than through the FFI.
"""

from datetime import date, timedelta
from functools import lru_cache

from . import native


def easter(year: int) -> date:
    # Anonymous Gregorian algorithm (Meeus/Jones/Butcher).
    a = year % 19
    b, c = divmod(year, 100)
    d, e = divmod(b, 4)
    f = (b + 8) // 25
    g = (b - f + 1) // 3
    h = (19 * a + b - d - g + 15) % 30
    i, k = divmod(c, 4)
    l = (32 + 2 * e + 2 * i - h - k) % 7
    m = (a + 11 * h + 22 * l) // 451
    month, day = divmod(h + l - 7 * m + 114, 31)
    return date(year, month, day + 1)


@lru_cache(maxsize=256)
def holidays(year: int) -> frozenset[date]:
    e = easter(year)
    fixed = [(1, 1), (4, 21), (5, 1), (9, 7), (10, 12), (11, 2), (11, 15), (12, 25)]
    days = {date(year, m, d) for m, d in fixed}
    if year >= 2024:  # Dia da Consciência Negra became a national holiday (Lei 14.759/2023)
        days.add(date(year, 11, 20))
    days |= {e - timedelta(days=48), e - timedelta(days=47), e - timedelta(days=2), e + timedelta(days=60)}
    return frozenset(days)


def is_business_day(d: date) -> bool:
    return d.weekday() < 5 and d not in holidays(d.year)


# Below these sizes the Python loop beats the FFI round trip (measured: span 2 days 1.0 vs 1.2 µs, span 5 days 2.1
# vs 1.0 µs; n = 1 business day 0.8 vs 1.0+ µs), so the wrappers keep it.
_NATIVE_MIN_SPAN = 4
_NATIVE_MIN_STEPS = 3


def business_days(start: date, end: date) -> int:
    """Business days in [start, end) — the DU count used by ANBIMA/Tesouro."""
    if type(start) is date and type(end) is date:  # datetimes / subclasses keep the Python path
        a, b = start.toordinal(), end.toordinal()
        if b - a >= _NATIVE_MIN_SPAN:  # shorter walks are faster in Python than through the FFI
            nat = native.module()
            if nat is not None:
                return nat.calendar_br_business_days(a, b)
    return _business_days_py(start, end)


def _business_days_py(start: date, end: date) -> int:
    """Reference implementation of the Rust twin (sidecar/native/src/calendar_br.rs, business_days_ord) that
    business_days runs when the extension is built (native.py). Change both together; test_native_calendar_br checks
    that they agree exactly."""
    if end <= start:
        return 0
    n = 0
    d = start
    while d < end:
        if is_business_day(d):
            n += 1
        d += timedelta(days=1)
    return n


def add_business_days(d: date, n: int) -> date:
    if type(d) is date and type(n) is int and _NATIVE_MIN_STEPS <= n < 1 << 62:
        nat = native.module()
        if nat is not None:
            return date.fromordinal(nat.calendar_br_add_business_days(d.toordinal(), n))
    return _add_business_days_py(d, n)


def _add_business_days_py(d: date, n: int) -> date:
    """Reference implementation of the Rust twin (calendar_br.rs, add_business_days_ord) that add_business_days
    runs when the extension is built. Change both together; test_native_calendar_br checks that they agree."""
    while n > 0:
        d += timedelta(days=1)
        if is_business_day(d):
            n -= 1
    return d
