"""Settlement calendars of the main currencies, by rule (no source to fetch): USD (Federal Reserve), EUR (TARGET), GBP,
JPY, CHF, CAD, AUD, NZD, SEK, NOK, DKK, BRL (ANBIMA rule, calendar_br), MXN. Other currencies: weekends only — the answer
says which ones have a calendar. One-off days (a royal funeral, an extra holiday) are not in a rule and are not here."""

from datetime import date, timedelta
from functools import lru_cache

from . import calendar_br

HAVE = ("USD", "EUR", "GBP", "JPY", "CHF", "CAD", "AUD", "NZD", "SEK", "NOK", "DKK", "BRL", "MXN")


def nth(y: int, m: int, wd: int, n: int) -> date:
    """n-th weekday of a month (n < 0 counts from the end)."""
    if n > 0:
        first = date(y, m, 1)
        return first + timedelta(days=(wd - first.weekday()) % 7 + 7 * (n - 1))
    last = date(y + m // 12, m % 12 + 1, 1) - timedelta(days=1)
    return last - timedelta(days=(last.weekday() - wd) % 7 + 7 * (-n - 1))


def _monday(d: date) -> date:
    """A weekend holiday moved to the next Monday."""
    return d + timedelta(days=7 - d.weekday()) if d.weekday() >= 5 else d


def _sunday(d: date) -> date:
    """US and JP rule: a Sunday holiday is kept on Monday (Saturdays are not moved)."""
    return d + timedelta(days=1) if d.weekday() == 6 else d


def _xmas(y: int) -> set[date]:
    """25 and 26 December with substitute days (UK, CA, AU, NZ)."""
    a, b = date(y, 12, 25), date(y, 12, 26)
    out = {_monday(a)}
    s = b
    while s.weekday() >= 5 or s in out:
        s += timedelta(days=1)
    return out | {s}


def _japan(y: int) -> set[date]:
    spring = int(20.8431 + 0.242194 * (y - 1980) - (y - 1980) // 4)
    autumn = int(23.2488 + 0.242194 * (y - 1980) - (y - 1980) // 4)
    base = {date(y, 1, 1), nth(y, 1, 0, 2), date(y, 2, 11), date(y, 2, 23), date(y, 3, spring), date(y, 4, 29), date(y, 5, 3), date(y, 5, 4), date(y, 5, 5),
            nth(y, 7, 0, 3), date(y, 8, 11), nth(y, 9, 0, 3), date(y, 9, autumn), nth(y, 10, 0, 2), date(y, 11, 3), date(y, 11, 23)}
    out = set(base)
    for d in base:
        if d.weekday() == 6:  # moved to the next day that is not itself a holiday
            s = d + timedelta(days=1)
            while s in base:
                s += timedelta(days=1)
            out.add(s)
    for d in base:  # a day between two holidays
        if d + timedelta(days=2) in base and d + timedelta(days=1) not in base:
            out.add(d + timedelta(days=1))
    return out | {date(y, 1, 2), date(y, 1, 3), date(y, 12, 31)}  # bank holidays of the turn of the year


@lru_cache(maxsize=2000)
def holidays(ccy: str, y: int) -> frozenset[date]:
    e = calendar_br.easter(y)
    gf, em = e - timedelta(days=2), e + timedelta(days=1)
    ny = date(y, 1, 1)
    if ccy == "USD":
        s = {_sunday(ny), nth(y, 1, 0, 3), nth(y, 2, 0, 3), nth(y, 5, 0, -1), _sunday(date(y, 6, 19)), _sunday(date(y, 7, 4)), nth(y, 9, 0, 1), nth(y, 10, 0, 2),
             _sunday(date(y, 11, 11)), nth(y, 11, 3, 4), _sunday(date(y, 12, 25))}
    elif ccy == "EUR":
        s = {ny, gf, em, date(y, 5, 1), date(y, 12, 25), date(y, 12, 26)}
    elif ccy == "GBP":
        s = {_monday(ny), gf, em, nth(y, 5, 0, 1), nth(y, 5, 0, -1), nth(y, 8, 0, -1), *_xmas(y)}
    elif ccy == "JPY":
        s = _japan(y)
    elif ccy == "CHF":
        s = {ny, date(y, 1, 2), gf, em, date(y, 5, 1), e + timedelta(days=39), e + timedelta(days=50), date(y, 8, 1), date(y, 12, 25), date(y, 12, 26)}
    elif ccy == "CAD":
        s = {_monday(ny), nth(y, 2, 0, 3), gf, date(y, 5, 24) - timedelta(days=date(y, 5, 24).weekday()), _monday(date(y, 7, 1)), nth(y, 8, 0, 1), nth(y, 9, 0, 1),
             _monday(date(y, 9, 30)), nth(y, 10, 0, 2), _monday(date(y, 11, 11)), *_xmas(y)}
    elif ccy == "AUD":
        s = {_monday(ny), _monday(date(y, 1, 26)), gf, em, date(y, 4, 25), nth(y, 6, 0, 2), nth(y, 8, 0, 1), nth(y, 10, 0, 1), *_xmas(y)}
    elif ccy == "NZD":
        s = {_monday(ny), _monday(date(y, 1, 2)) if date(y, 1, 1).weekday() < 5 else date(y, 1, 4), _monday(date(y, 2, 6)), gf, em, _monday(date(y, 4, 25)), nth(y, 6, 0, 1),
             nth(y, 10, 0, 4), *_xmas(y)}
    elif ccy == "SEK":
        mid = next(date(y, 6, d) for d in range(19, 26) if date(y, 6, d).weekday() == 4)
        s = {ny, date(y, 1, 6), gf, em, date(y, 5, 1), e + timedelta(days=39), date(y, 6, 6), mid, date(y, 12, 24), date(y, 12, 25), date(y, 12, 26), date(y, 12, 31)}
    elif ccy == "NOK":
        s = {ny, gf - timedelta(days=1), gf, em, date(y, 5, 1), date(y, 5, 17), e + timedelta(days=39), e + timedelta(days=50), date(y, 12, 25), date(y, 12, 26)}
    elif ccy == "DKK":
        s = {ny, gf - timedelta(days=1), gf, em, e + timedelta(days=39), e + timedelta(days=40), e + timedelta(days=50), date(y, 6, 5), date(y, 12, 24), date(y, 12, 25),
             date(y, 12, 26), date(y, 12, 31)}
    elif ccy == "BRL":
        s = set(calendar_br.holidays(y))
    elif ccy == "MXN":
        s = {ny, nth(y, 2, 0, 1), nth(y, 3, 0, 3), gf - timedelta(days=1), gf, date(y, 5, 1), date(y, 9, 16), date(y, 11, 2), nth(y, 11, 0, 3), date(y, 12, 12), date(y, 12, 25)}
    else:
        s = {ny, date(y, 12, 25)}
    return frozenset(s)


def is_off(d: date, ccys) -> bool:
    return d.weekday() >= 5 or any(d in holidays(c, d.year) for c in ccys)


def add_business(d: date, n: int, ccys) -> date:
    while n > 0:
        d += timedelta(days=1)
        if not is_off(d, ccys):
            n -= 1
    return d


def h_holidays(q):
    ccys = [c.strip().upper() for c in (q.get("ccys") or "").split(",") if c.strip()][:4]
    if not ccys:
        raise ValueError("informe as moedas (ccys=EUR,USD) / provide the currencies (ccys=EUR,USD)")
    y0 = date.today().year - 1
    days = sorted({d.isoformat() for c in ccys for y in range(y0, y0 + 13) for d in holidays(c, y) if d.weekday() < 5})
    return {"ccys": ccys, "calendars": [c for c in ccys if c in HAVE], "missing": [c for c in ccys if c not in HAVE], "from": f"{y0}-01-01", "to": f"{y0 + 12}-12-31",
            "holidays": days, "source": "regras dos calendários oficiais / official calendar rules"}


ROUTES = [(r"^/api/fx/holidays$", h_holidays)]
