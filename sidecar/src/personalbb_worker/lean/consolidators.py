"""Consolidators on daily bars: n-bar, calendar (weekly / monthly / quarterly / yearly), Renko on closes, and
sequential chaining. A period shorter than a day (Resolution.HOUR, timedelta(minutes=30)…) passes each daily bar
through unchanged (the engine logs that intraday consolidation runs on daily bars). Calendar bars are emitted when
the first bar of the next period arrives (one session after the period's last bar)."""

from datetime import timedelta

from .data import TradeBar
from .indicators import EventHandler
from .naming import Pascal


class Calendar:
    """Calendar.WEEKLY / MONTHLY / QUARTERLY / YEARLY period keys (also callable as LEAN's Calendar.Weekly)."""

    @staticmethod
    def _week(t):
        return t.isocalendar()[:2]

    @staticmethod
    def _month(t):
        return (t.year, t.month)

    @staticmethod
    def _quarter(t):
        return (t.year, (t.month - 1) // 3)

    @staticmethod
    def _year(t):
        return t.year


Calendar.WEEKLY = Calendar.Weekly = ("calendar", Calendar._week)
Calendar.MONTHLY = Calendar.Monthly = ("calendar", Calendar._month)
Calendar.QUARTERLY = Calendar.Quarterly = ("calendar", Calendar._quarter)
Calendar.YEARLY = Calendar.Yearly = ("calendar", Calendar._year)


class DataConsolidator(Pascal):
    def __init__(self):
        self.data_consolidated = EventHandler()
        self.consolidated = None
        self.working_data = None
        self.input_type = TradeBar
        self.output_type = TradeBar

    def _emit(self, bar):
        self.consolidated = bar
        self.data_consolidated(self, bar)

    def scan(self, current_local_time):
        pass

    def reset(self):
        self.working_data = None

    def dispose(self):
        pass


class TradeBarConsolidator(DataConsolidator):
    def __init__(self, period=None, *a, **k):
        super().__init__()
        self.count = None
        self.calendar = None
        self.passthrough = False
        if isinstance(period, tuple) and period and period[0] == "calendar":
            self.calendar = period[1]
        elif callable(period) and not isinstance(period, (int, timedelta)):
            self.calendar = _calendar_from_func(period)
        elif isinstance(period, timedelta):
            days = period.total_seconds() / 86400
            if days <= 1:
                self.passthrough = True
            else:
                self.calendar = _span_key(period)
        elif isinstance(period, int) and not hasattr(period, "owner"):
            self.count = max(1, int(period))
        else:  # a Resolution: daily or finer -> one bar per day
            self.passthrough = True
        self._n = 0
        self._key = None

    @staticmethod
    def from_resolution(resolution):
        return TradeBarConsolidator(resolution)

    def update(self, bar):
        if self.passthrough:
            self._emit(bar.clone() if hasattr(bar, "clone") else bar)
            return
        if self.calendar is not None:
            k = self.calendar(bar.time)
            if self._key is not None and k != self._key and self.working_data is not None:
                self._emit(self.working_data)
                self.working_data = None
            self._key = k
            self._merge(bar)
            return
        self._merge(bar)
        self._n += 1
        if self._n >= self.count:
            self._emit(self.working_data)
            self.working_data, self._n = None, 0

    def _merge(self, bar):
        w = self.working_data
        if w is None:
            w = bar.clone() if hasattr(bar, "clone") else TradeBar(bar.time, bar.symbol, bar.value, bar.value, bar.value, bar.value, 0)
            self.working_data = w
            return
        w.high = max(w.high, bar.high)
        w.low = min(w.low, bar.low)
        w.close = bar.close
        w.volume += getattr(bar, "volume", 0.0)
        w.end_time = bar.end_time
        w.period = (w.end_time - w.time) if w.end_time and w.time else w.period


QuoteBarConsolidator = TradeBarConsolidator
BaseDataConsolidator = TradeBarConsolidator
TickConsolidator = TradeBarConsolidator
TickQuoteBarConsolidator = TradeBarConsolidator
DynamicDataConsolidator = TradeBarConsolidator
IdentityDataConsolidator = TradeBarConsolidator


def _span_key(period: timedelta):
    days = max(1, int(round(period.total_seconds() / 86400)))
    if days == 7:
        return Calendar._week
    if 28 <= days <= 31:
        return Calendar._month
    return lambda t: (t.toordinal() // days)


def _calendar_from_func(f):
    """LEAN calendar functions take a datetime and return a CalendarInfo(start, period); use (start) as the key."""
    def k(t):
        info = f(t)
        return getattr(info, "start", info)
    return k


class CalendarInfo(Pascal):
    def __init__(self, start, period):
        self.start, self.period = start, period


class RenkoConsolidator(DataConsolidator):
    """Classic Renko on closing prices: a brick each time the close moves bar_size from the last brick's close."""

    def __init__(self, bar_size, *a, **k):
        super().__init__()
        self.bar_size = float(bar_size) if not callable(bar_size) else 1.0
        self._last = None

    def update(self, bar):
        p = bar.value
        if self._last is None:
            self._last = p
            return
        while abs(p - self._last) >= self.bar_size:
            step = self.bar_size if p > self._last else -self.bar_size
            o, c = self._last, self._last + step
            b = TradeBar(bar.time, bar.symbol, o, max(o, c), min(o, c), c, getattr(bar, "volume", 0.0))
            self._last = c
            self._emit(b)


ClassicRenkoConsolidator = RenkoConsolidator
VolumeRenkoConsolidator = RenkoConsolidator


class RangeConsolidator(DataConsolidator):
    """Range bars from daily bars: a bar closes when its high − low reaches `range` (in price units)."""

    def __init__(self, range_size, *a, **k):
        super().__init__()
        self.range = float(range_size)

    def update(self, bar):
        w = self.working_data
        if w is None:
            self.working_data = bar.clone()
        else:
            w.high, w.low, w.close = max(w.high, bar.high), min(w.low, bar.low), bar.close
            w.volume += bar.volume
        if self.working_data.high - self.working_data.low >= self.range:
            self._emit(self.working_data)
            self.working_data = None


ClassicRangeConsolidator = RangeConsolidator


class SequentialConsolidator(DataConsolidator):
    def __init__(self, first, second):
        super().__init__()
        self.first, self.second = first, second
        first.data_consolidated += lambda s, b: second.update(b)
        second.data_consolidated += lambda s, b: self._emit(b)

    def update(self, bar):
        self.first.update(bar)
