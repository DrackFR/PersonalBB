"""Open / closed state of the main equity markets for the status bar (GET /api/markets/hours).

* B3: sessions from futures.is_trading_day (national holidays, Dec 24, the year's last business day); regular
  session 10:00 to 17:00 BRT while the US is on daylight time, 18:00 otherwise (monitorflags.b3_close).
* NYSE (Nasdaq keeps the same hours): 09:30–16:00 New York time; NYSE full-day holidays computed from their rules
  (weekend dates observed on the Friday before / Monday after; New Year's Day on a Saturday is not observed).
  Early closes (13:00 on the day after Thanksgiving, Christmas Eve, July 3) are not modelled.
Times are computed without tz databases (the embedded Python has none): BRT is UTC-3 all year, New York is
UTC-4 during US daylight time and UTC-5 otherwise.
"""

from datetime import date, datetime, timedelta, timezone

from .calendar_br import easter
from .futures import is_trading_day
from .monitorflags import BRT, _us_dst, b3_close


def _nth_weekday(year: int, month: int, weekday: int, n: int) -> date:
    """n-th weekday (0 = Monday) of the month; n = -1 is the last one."""
    if n > 0:
        first = date(year, month, 1)
        return first + timedelta(days=(weekday - first.weekday()) % 7 + 7 * (n - 1))
    last = (date(year + (month == 12), month % 12 + 1, 1)) - timedelta(days=1)
    return last - timedelta(days=(last.weekday() - weekday) % 7)


def _observed(d: date) -> date:
    return d - timedelta(days=1) if d.weekday() == 5 else d + timedelta(days=1) if d.weekday() == 6 else d


def nyse_holidays(year: int) -> frozenset[date]:
    days = {
        _nth_weekday(year, 1, 0, 3),   # Martin Luther King Jr. Day
        _nth_weekday(year, 2, 0, 3),   # Washington's Birthday
        easter(year) - timedelta(days=2),  # Good Friday
        _nth_weekday(year, 5, 0, -1),  # Memorial Day
        _observed(date(year, 7, 4)),
        _nth_weekday(year, 9, 0, 1),   # Labor Day
        _nth_weekday(year, 11, 3, 4),  # Thanksgiving
        _observed(date(year, 12, 25)),
    }
    if year >= 2022:  # Juneteenth: NYSE first closed for it on 2022-06-20 (observed Monday)
        days.add(_observed(date(year, 6, 19)))
    if date(year, 1, 1).weekday() != 5:  # a Saturday New Year's Day is not moved to Dec 31
        days.add(_observed(date(year, 1, 1)))
    return frozenset(days)


def _ny(d: date) -> timezone:
    return timezone(timedelta(hours=-4 if _us_dst(d) else -5))


def _sessions(market: str, d: date) -> tuple[datetime, datetime] | None:
    if market == "B3":
        return (datetime(d.year, d.month, d.day, 10, tzinfo=BRT), b3_close(d)) if is_trading_day(d) else None
    if d.weekday() >= 5 or d in nyse_holidays(d.year):
        return None
    tz = _ny(d)
    return datetime(d.year, d.month, d.day, 9, 30, tzinfo=tz), datetime(d.year, d.month, d.day, 16, tzinfo=tz)


def state(market: str, now: datetime) -> dict:
    """{market, open, closes_at | opens_at (UTC ISO), reason}: today's session if it is on, else the next one."""
    local = now.astimezone(BRT if market == "B3" else _ny(now.astimezone(timezone(timedelta(hours=-5))).date()))
    d = local.date()
    s = _sessions(market, d)
    if s and s[0] <= now < s[1]:
        return {"market": market, "open": True, "closes_at": s[1].astimezone(timezone.utc).isoformat()}
    reason = "holiday" if d.weekday() < 5 and not s else "weekend" if not s else "before" if now < s[0] else "after"
    for i in range(0 if s and now < s[0] else 1, 15):
        nxt = _sessions(market, d + timedelta(days=i))
        if nxt:
            return {"market": market, "open": False, "reason": reason, "opens_at": nxt[0].astimezone(timezone.utc).isoformat()}
    return {"market": market, "open": False, "reason": reason, "opens_at": None}


def h_hours(q):
    now = datetime.now(timezone.utc)
    return {"time": now.isoformat(timespec="seconds"), "markets": [state(m, now) for m in ("B3", "NYSE")]}


ROUTES_GET = [(r"^/api/markets/hours$", h_hours)]
