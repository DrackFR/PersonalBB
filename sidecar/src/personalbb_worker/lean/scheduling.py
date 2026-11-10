"""self.schedule.on(date_rules.X, time_rules.Y, callback) on a daily-bar timeline.

Date rules are evaluated on the backtest's session calendar (the union of the subscribed securities' bar dates):
every_day, every(DayOfWeek…), week_start / week_end, month_start / month_end, year_start / year_end (each with a
trading-day offset), on(dates), today / tomorrow. Time rules give a time of day: at(h, m), after_market_open(symbol,
minutes), before_market_close(symbol, minutes), noon, midnight. Intraday repetition (time_rules.every(…)) fires once a
day at the open (logged). Market hours: US 09:30–16:00, B3 10:00–17:00, crypto / forex 00:00–24:00.
How an event's time maps to prices and fills is described in engine.py.
"""

from datetime import date, datetime, time, timedelta

from .enums import DayOfWeek
from .naming import Pascal
from .symbols import key

HOURS = {"US": (time(9, 30), time(16, 0)), "B3": (time(10, 0), time(17, 0)), "CRYPTO": (time(0, 0), time(23, 59, 59)),
         "FX": (time(0, 0), time(23, 59, 59)), "YF": (time(9, 0), time(17, 0))}


class DateRule(Pascal):
    def __init__(self, name, test):
        self.name, self._test = name, test

    def matches(self, d: date, cal) -> bool:
        return self._test(d, cal)

    def get_dates(self, start, end):
        out, d = [], start.date() if isinstance(start, datetime) else start
        e = end.date() if isinstance(end, datetime) else end
        while d <= e:
            out.append(d)
            d += timedelta(days=1)
        return out


class TimeRule(Pascal):
    def __init__(self, name, tod: time | None, every: timedelta | None = None):
        self.name, self.tod, self.every = name, tod, every


class Calendar:
    """Session positions used by the date rules: index of a date inside its week / month / year from the start and
    from the end."""

    def __init__(self, dates: list[date]):
        self.dates = list(dates)
        self.pos: dict[date, dict] = {}
        for kind, keyf in (("w", lambda d: d.isocalendar()[:2]), ("m", lambda d: (d.year, d.month)), ("y", lambda d: d.year)):
            groups: dict = {}
            for d in self.dates:
                groups.setdefault(keyf(d), []).append(d)
            for g in groups.values():
                n = len(g)
                for i, d in enumerate(g):
                    p = self.pos.setdefault(d, {})
                    p[kind] = i
                    p[kind + "e"] = n - 1 - i

    def at(self, d: date, kind: str) -> int:
        return self.pos.get(d, {}).get(kind, -1)


def _py_weekday(dow) -> int:
    return (int(dow) - 1) % 7  # LEAN DayOfWeek: Sunday = 0; Python: Monday = 0


class DateRules(Pascal):
    def __init__(self, algo=None):
        self._algo = algo

    def every_day(self, symbol=None):
        return DateRule("EveryDay", lambda d, cal: True)

    def every(self, *days):
        flat = []
        for x in days:
            flat.extend(x if isinstance(x, (list, tuple)) else [x])
        wds = {_py_weekday(x) for x in flat}
        return DateRule("Every", lambda d, cal: d.weekday() in wds)

    def week_start(self, symbol=None, days_offset=0):
        if isinstance(symbol, int) and not isinstance(symbol, bool):
            symbol, days_offset = None, symbol
        return DateRule("WeekStart", lambda d, cal: cal.at(d, "w") == days_offset)

    def week_end(self, symbol=None, days_offset=0):
        if isinstance(symbol, int) and not isinstance(symbol, bool):
            symbol, days_offset = None, symbol
        return DateRule("WeekEnd", lambda d, cal: cal.at(d, "we") == days_offset)

    def month_start(self, symbol=None, days_offset=0):
        if isinstance(symbol, int) and not isinstance(symbol, bool):
            symbol, days_offset = None, symbol
        return DateRule("MonthStart", lambda d, cal: cal.at(d, "m") == days_offset)

    def month_end(self, symbol=None, days_offset=0):
        if isinstance(symbol, int) and not isinstance(symbol, bool):
            symbol, days_offset = None, symbol
        return DateRule("MonthEnd", lambda d, cal: cal.at(d, "me") == days_offset)

    def year_start(self, symbol=None, days_offset=0):
        if isinstance(symbol, int) and not isinstance(symbol, bool):
            symbol, days_offset = None, symbol
        return DateRule("YearStart", lambda d, cal: cal.at(d, "y") == days_offset)

    def year_end(self, symbol=None, days_offset=0):
        if isinstance(symbol, int) and not isinstance(symbol, bool):
            symbol, days_offset = None, symbol
        return DateRule("YearEnd", lambda d, cal: cal.at(d, "ye") == days_offset)

    def on(self, *args):
        if len(args) == 3 and all(isinstance(a, int) for a in args):
            targets = {date(*args)}
        else:
            targets = set()
            for a in args:
                for x in (a if isinstance(a, (list, tuple, set)) else [a]):
                    targets.add(x.date() if isinstance(x, datetime) else x)
        return DateRule("On", lambda d, cal: d in targets)

    @property
    def today(self):
        first = {}

        def t(d, cal):
            first.setdefault("d", d)
            return d == first["d"]
        return DateRule("Today", t)

    @property
    def tomorrow(self):
        first = {}

        def t(d, cal):
            first.setdefault("d", d)
            return d > first["d"] and "done" not in first and not first.update(done=True)
        return DateRule("Tomorrow", t)


class TimeRules(Pascal):
    def __init__(self, algo=None):
        self._algo = algo

    def _hours(self, symbol):
        if self._algo is None or symbol is None:
            return HOURS["US"]
        sec = self._algo.securities.get(symbol) if hasattr(self._algo, "securities") else None
        market = getattr(sec, "_market", None) if sec is not None else None
        if market is None and self._algo is not None:
            market = self._algo._market_of(key(symbol))
        return HOURS.get(market or "US", HOURS["US"])

    def at(self, hour, minute=0, second=0, *a):
        if not isinstance(second, (int, float)):  # at(h, m, TimeZones.UTC): the zone is ignored (exchange time)
            second = 0
        if not isinstance(minute, (int, float)):
            minute = 0
        if isinstance(hour, timedelta):
            secs = int(hour.total_seconds())
            hour, minute, second = secs // 3600, (secs % 3600) // 60, secs % 60
        return TimeRule(f"At {hour:02d}:{minute:02d}", time(int(hour) % 24, int(minute), int(second)))

    def after_market_open(self, symbol=None, minutes_after_open=0, extended_market_open=False):
        o, _ = self._hours(symbol)
        t = (datetime.combine(date(2000, 1, 3), o) + timedelta(minutes=float(minutes_after_open))).time()
        return TimeRule(f"AfterMarketOpen {minutes_after_open}", t)

    def before_market_close(self, symbol=None, minutes_before_close=0, extended_market_close=False):
        _, c = self._hours(symbol)
        t = (datetime.combine(date(2000, 1, 3), c) - timedelta(minutes=float(minutes_before_close))).time()
        return TimeRule(f"BeforeMarketClose {minutes_before_close}", t)

    def after_market_close(self, symbol=None, minutes_after_close=0, extended_market_close=False):
        _, c = self._hours(symbol)
        t = (datetime.combine(date(2000, 1, 3), c) + timedelta(minutes=float(minutes_after_close))).time()
        return TimeRule(f"AfterMarketClose {minutes_after_close}", t)

    def before_market_open(self, symbol=None, minutes_before_open=0, extended_market_open=False):
        o, _ = self._hours(symbol)
        t = (datetime.combine(date(2000, 1, 3), o) - timedelta(minutes=float(minutes_before_open))).time()
        return TimeRule(f"BeforeMarketOpen {minutes_before_open}", t)

    def every(self, interval):
        return TimeRule("Every", None, interval if isinstance(interval, timedelta) else timedelta(minutes=float(interval)))

    @property
    def noon(self):
        return TimeRule("Noon", time(12, 0))

    @property
    def midnight(self):
        return TimeRule("Midnight", time(0, 0))

    @property
    def now(self):
        return TimeRule("Now", None)

    def market_open(self, symbol=None, minutes=0, extended=False):
        return self.after_market_open(symbol, minutes)

    def market_close(self, symbol=None, minutes=0, extended=False):
        return self.before_market_close(symbol, minutes)


class ScheduledEvent(Pascal):
    def __init__(self, name, date_rule, time_rule, callback):
        self.name, self.date_rule, self.time_rule, self.callback = name, date_rule, time_rule, callback
        self.enabled = True
        self.next_event_utc_time = None


class ScheduleManager(Pascal):
    def __init__(self, algo):
        self._algo = algo
        self.events: list[ScheduledEvent] = []
        self.date_rules = DateRules(algo)
        self.time_rules = TimeRules(algo)

    def on(self, *args):
        """on(date_rule, time_rule, callback) or on(name, date_rule, time_rule, callback)."""
        if args and isinstance(args[0], str):
            name, dr, tr, cb = args[0], args[1], args[2], args[3]
        elif len(args) == 3:
            dr, tr, cb = args
            name = getattr(cb, "__name__", "event")
        elif len(args) == 2:  # on(date_rule, callback): midnight
            dr, cb = args
            tr, name = TimeRule("Midnight", time(0, 0)), getattr(cb, "__name__", "event")
        else:
            raise TypeError("schedule.on(date_rule, time_rule, callback)")
        ev = ScheduledEvent(name, dr, tr, cb)
        self.events.append(ev)
        return ev

    Event = on

    def remove(self, ev):
        if ev in self.events:
            self.events.remove(ev)

    def training_now(self, cb):
        cb()

    def training(self, *args):
        cb = args[-1]
        if len(args) == 1:
            cb()
            return None
        return self.on(*args)

