"""Market data objects: TradeBar / QuoteBar, the per-time-step Slice handed to on_data, RollingWindow."""

from datetime import timedelta

from .naming import Pascal
from .symbols import Symbol, SymbolDict, as_symbol


class BaseData(Pascal):
    def __init__(self, time=None, symbol=None, value=0.0, end_time=None):
        self.time = time
        self.end_time = end_time if end_time is not None else time
        self.symbol = as_symbol(symbol) if symbol is not None else None
        self.value = float(value or 0.0)
        self.data_type = 0

    @property
    def price(self):
        return self.value

    def __repr__(self):
        return f"{self.symbol}: {self.value}"


class Bar(Pascal):
    def __init__(self, open=0.0, high=0.0, low=0.0, close=0.0):
        self.open, self.high, self.low, self.close = float(open), float(high), float(low), float(close)

    def update(self, value):
        value = float(value)
        if self.open == 0:
            self.open = self.high = self.low = value
        self.high = max(self.high, value)
        self.low = min(self.low, value)
        self.close = value


class TradeBar(BaseData):
    """OHLCV bar. time = start of the bar, end_time = its end (daily: the session's close)."""

    def __init__(self, time=None, symbol=None, open=0.0, high=0.0, low=0.0, close=0.0, volume=0.0, period=None):
        super().__init__(time, symbol, close)
        self.open, self.high, self.low = float(open or 0.0), float(high or 0.0), float(low or 0.0)
        self.volume = float(volume or 0.0)
        self.period = period if period is not None else timedelta(days=1)
        self.end_time = (time + self.period) if time is not None else None

    @property
    def close(self):
        return self.value

    @close.setter
    def close(self, v):
        self.value = float(v)

    def update(self, last_trade, bid_price=None, ask_price=None, volume=0.0, bid_size=None, ask_size=None):
        p = float(last_trade)
        if self.open == 0:
            self.open = self.high = self.low = p
        self.high, self.low = max(self.high, p), min(self.low, p)
        self.value = p
        self.volume += float(volume or 0.0)

    def clone(self):
        b = TradeBar(self.time, self.symbol, self.open, self.high, self.low, self.close, self.volume, self.period)
        b.end_time = self.end_time
        return b

    def __repr__(self):
        return (f"{self.symbol}: O: {self.open:.4f} H: {self.high:.4f} L: {self.low:.4f} C: {self.close:.4f} "
                f"V: {self.volume:.0f}")


class QuoteBar(TradeBar):
    """A quote bar built from the daily trade bar (bid = ask = the trade prices: no spread data here)."""

    def __init__(self, time=None, symbol=None, bid=None, last_bid_size=0.0, ask=None, last_ask_size=0.0, period=None):
        b = bid or ask or Bar()
        super().__init__(time, symbol, b.open, b.high, b.low, b.close, 0.0, period)
        self.bid = bid or Bar(b.open, b.high, b.low, b.close)
        self.ask = ask or Bar(b.open, b.high, b.low, b.close)
        self.last_bid_size, self.last_ask_size = last_bid_size, last_ask_size

    @staticmethod
    def from_trade(tb: TradeBar) -> "QuoteBar":
        q = QuoteBar(tb.time, tb.symbol, Bar(tb.open, tb.high, tb.low, tb.close), 0.0,
                     Bar(tb.open, tb.high, tb.low, tb.close), 0.0, tb.period)
        q.end_time = tb.end_time
        q.volume = tb.volume
        return q


class Tick(BaseData):
    def __init__(self, time=None, symbol=None, value=0.0, bid_price=0.0, ask_price=0.0, quantity=0.0):
        super().__init__(time, symbol, value)
        self.bid_price, self.ask_price, self.quantity = bid_price, ask_price, quantity
        self.last_price = value
        self.tick_type = 0


class Dividend(BaseData):
    def __init__(self, symbol=None, time=None, distribution=0.0, reference_price=0.0):
        super().__init__(time, symbol, distribution)
        self.distribution = distribution
        self.reference_price = reference_price


class Split(BaseData):
    def __init__(self, symbol=None, time=None, price=0.0, split_factor=1.0, type=None):
        super().__init__(time, symbol, price)
        self.split_factor = split_factor
        self.type = type


class DataDictionary(SymbolDict):
    """A SymbolDict that answers a missing key with KeyError (as LEAN) and has LEAN's helper names."""

    def get_value(self, k):
        return self.get(k)


class TradeBars(DataDictionary):
    pass


class QuoteBars(DataDictionary):
    pass


class Slice(DataDictionary):
    """Everything that arrived at one time step, keyed by symbol (data["SPY"], data[symbol])."""

    def __init__(self, time=None, bars=None, quote_bars=None):
        super().__init__()
        self.time = time
        self.utc_time = time
        self.bars = TradeBars()
        self.quote_bars = QuoteBars()
        self.ticks = DataDictionary()
        self.splits = DataDictionary()
        self.dividends = DataDictionary()
        self.delistings = DataDictionary()
        self.symbol_changed_events = DataDictionary()
        self.margin_interest_rates = DataDictionary()
        self.option_chains = DataDictionary()
        self.future_chains = DataDictionary()
        for b in (bars or []):
            self.bars[b.symbol] = b
            self[b.symbol] = b
        for q in (quote_bars or []):
            self.quote_bars[q.symbol] = q
            if q.symbol not in self:
                self[q.symbol] = q

    # Pascal access for the attributes above (a dict subclass has no instance __getattr__ chain from Pascal)
    def __getattr__(self, name):
        from .naming import snake
        alt = snake(name)
        if alt != name and alt in self.__dict__:
            return self.__dict__[alt]
        if alt != name and hasattr(type(self), alt):
            return getattr(self, alt)
        raise AttributeError(name)

    @property
    def has_data(self):
        return len(self) > 0

    @property
    def keys_(self):
        return list(self.keys())

    def get(self, k, default=None):
        if isinstance(k, type):
            if issubclass(k, QuoteBar):
                return self.quote_bars
            if issubclass(k, TradeBar):
                return self.bars
            if issubclass(k, Tick):
                return self.ticks
            return DataDictionary()
        return super().get(k, default)

    def contains_key(self, k):
        return k in self

    ContainsKey = contains_key


class RollingWindow(Pascal):
    """Fixed-size window, newest first: w[0] is the latest value. RollingWindow[TradeBar](10) works as in LEAN."""

    def __class_getitem__(cls, item):
        return cls

    def __init__(self, size: int, *args):
        if isinstance(size, type):  # RollingWindow(TradeBar, 5) style
            size = args[0] if args else 1
        self.size = int(size)
        self._items: list = []
        self.samples = 0
        self.most_recently_removed = None

    def add(self, item):
        self._items.insert(0, item)
        self.samples += 1
        if len(self._items) > self.size:
            self.most_recently_removed = self._items.pop()

    Add = add

    def reset(self):
        self._items.clear()
        self.samples = 0

    @property
    def count(self):
        return len(self._items)

    @property
    def is_ready(self):
        return len(self._items) >= self.size

    @property
    def IsReady(self):
        return self.is_ready

    @property
    def Count(self):
        return self.count

    def __getitem__(self, i):
        if isinstance(i, slice):
            return self._items[i]
        if i < 0:
            i += len(self._items)
        if i < 0 or i >= len(self._items):
            raise IndexError(f"RollingWindow index {i} out of range (count {len(self._items)})")
        return self._items[i]

    def __setitem__(self, i, v):
        self._items[i] = v

    def __len__(self):
        return len(self._items)

    def __iter__(self):
        return iter(list(self._items))

    def __repr__(self):
        return f"RollingWindow({self._items!r})"

    def to_list(self):
        return list(self._items)


def symbol_of(x) -> Symbol:
    return as_symbol(x)
