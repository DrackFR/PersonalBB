"""Brazilian national (ANBIMA-style) business-day calendar and DU/252 counting."""

from datetime import date, timedelta
from functools import lru_cache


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


def business_days(start: date, end: date) -> int:
    """Business days in [start, end) — the DU count used by ANBIMA/Tesouro."""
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
    while n > 0:
        d += timedelta(days=1)
        if is_business_day(d):
            n -= 1
    return d
