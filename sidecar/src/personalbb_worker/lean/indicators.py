"""LEAN technical indicators, stdlib only. Each follows LEAN's definition (stated per class where it matters):

  SMA        mean of the last n inputs; ready after n.
  EMA        k = 2/(n+1); the first input is the seed (identity), then x·k + prev·(1−k); ready after n (LEAN).
  Wilders    seeded with the SMA of the first n inputs, then (prev·(n−1) + x)/n; ready after n.
  RSI        Wilders averages of gains / losses (default), 100 − 100/(1 + gain/loss), 100 when the average loss is 0;
             ready after n+1 inputs.
  MACD       EMA(fast) − EMA(slow); signal = EMA(signal) of the MACD; histogram = MACD − signal; ready with the signal.
  BB         middle SMA(n), upper/lower = middle ± k·σ with σ the POPULATION standard deviation over n (LEAN).
  ATR        true range (first bar: high − low) smoothed by Wilders (default).
  STO        fast %K = 100·(close − min low)/(max high − min low) over n; %K = SMA(k) of fast; %D = SMA(d) of %K.
  ROC/ROCP   (x − x[n])/x[n] (×100 for ROCP/MOMP); MOM = x − x[n]; LOGR = ln(x/x[n]); ready after n+1.
  WILR       −100·(max high − close)/(max high − min low) over n.
  CCI        (typical − SMA(typical))/(0.015 · mean absolute deviation of typical).
  ADX        Wilder's directional movement (+DI, −DI and the Wilders average of DX).
  STD / VAR  population, over n.  MIN / MAX of the lows / highs over n for bars (of the value otherwise).

Indicators update from IndicatorDataPoint, (time, value), a plain number or a bar (data-point indicators take the
bar's close). `indicator.current.value`, `is_ready`, `samples`, `updated += handler`, `indicator[1]` (window) and
comparisons against numbers or other indicators work as in LEAN.
"""

import math
from collections import deque

from .data import BaseData, RollingWindow, TradeBar
from .enums import MovingAverageType
from .naming import Pascal


class EventHandler:
    """C#-style event: handler += f, handler -= f, handler(sender, args)."""

    def __init__(self):
        self._hs = []

    def __iadd__(self, h):
        self._hs.append(h)
        return self

    def __isub__(self, h):
        if h in self._hs:
            self._hs.remove(h)
        return self

    def __call__(self, *args):
        for h in list(self._hs):
            h(*args)

    def __len__(self):
        return len(self._hs)


class IndicatorDataPoint(BaseData):
    def __init__(self, time=None, value=0.0, symbol=None, *rest):
        # LEAN also has IndicatorDataPoint(symbol, time, value)
        if not isinstance(time, (type(None),)) and not hasattr(time, "year") and hasattr(value, "year"):
            symbol, time, value = time, value, symbol
        super().__init__(time, symbol, value if value is not None else 0.0)

    def __float__(self):
        return float(self.value)

    def __repr__(self):
        return f"{self.time}: {self.value}"

    def __str__(self):
        return str(self.value)


def _num(x) -> float:
    if isinstance(x, IndicatorBase):
        return x.current.value
    if isinstance(x, BaseData):
        return x.value
    return float(x)


class IndicatorBase(Pascal):
    warm_up_period = 1

    def __init__(self, name: str = "", period: int | None = None):
        self.name = name or type(self).__name__
        self.period = period
        self.samples = 0
        self.current = IndicatorDataPoint(None, 0.0)
        self.previous = IndicatorDataPoint(None, 0.0)
        self.window = RollingWindow(2)
        self.updated = EventHandler()
        self.consolidators = []

    # ---- input
    @staticmethod
    def _input(args):
        if len(args) >= 2:
            return IndicatorDataPoint(args[0], float(args[1]))
        x = args[0]
        if isinstance(x, (int, float)):
            return IndicatorDataPoint(None, float(x))
        return x

    def update(self, *args):
        inp = self._input(args)
        self.samples += 1
        value = self.compute_next_value(inp)
        self._set(getattr(inp, "end_time", None) or getattr(inp, "time", None), value, getattr(inp, "symbol", None))
        return self.is_ready

    def _set(self, time, value, symbol=None):
        self.previous = self.current
        self.current = IndicatorDataPoint(time, float(value), symbol)
        self.window.add(self.current)
        self.updated(self, self.current)

    def compute_next_value(self, inp):  # pragma: no cover - abstract
        raise NotImplementedError

    def reset(self):
        self.samples = 0
        self.current = IndicatorDataPoint(None, 0.0)
        self.previous = IndicatorDataPoint(None, 0.0)
        self.window.reset()
        for v in vars(self).values():
            if isinstance(v, IndicatorBase):
                v.reset()

    @property
    def is_ready(self):
        return self.samples >= self.warm_up_period

    @property
    def value(self):
        return self.current.value

    _LAZY = {"updated": EventHandler, "window": lambda: RollingWindow(2), "samples": int, "consolidators": list}

    def __getattr__(self, name):
        # user indicators that never call super().__init__() still get LEAN's bookkeeping attributes
        f = IndicatorBase._LAZY.get(name)
        if f is not None:
            v = f()
            self.__dict__[name] = v
            return v
        if name == "name":
            return type(self).__name__
        return super().__getattr__(name)

    def on_updated(self, point):
        """Fire `updated` (LEAN's OnUpdated, called by custom indicators after computing a value)."""
        self.updated(self, point)

    # ---- python conveniences
    def __getitem__(self, i):
        return self.window[i]

    def __float__(self):
        return float(self.current.value)

    def __repr__(self):
        return f"{self.name}: {self.current.value:.6g}"

    def __str__(self):
        return str(self.current.value)

    def __format__(self, spec):
        return format(self.current.value, spec)

    def __lt__(self, o):
        return self.current.value < _num(o)

    def __le__(self, o):
        return self.current.value <= _num(o)

    def __gt__(self, o):
        return self.current.value > _num(o)

    def __ge__(self, o):
        return self.current.value >= _num(o)

    def __add__(self, o):
        return self.current.value + _num(o)

    __radd__ = __add__

    def __sub__(self, o):
        return self.current.value - _num(o)

    def __rsub__(self, o):
        return _num(o) - self.current.value

    def __mul__(self, o):
        return self.current.value * _num(o)

    __rmul__ = __mul__

    def __truediv__(self, o):
        return self.current.value / _num(o)

    def __rtruediv__(self, o):
        return _num(o) / self.current.value

    def __neg__(self):
        return -self.current.value

    def __abs__(self):
        return abs(self.current.value)

    __hash__ = object.__hash__

    # ---- LEAN's extension methods as methods (rsi.of(…) is not LEAN, but IndicatorExtensions.of(sma, rsi) is)
    def of(self, first, wait_for_first_to_ready=True):
        return IndicatorExtensions.of(self, first, wait_for_first_to_ready)


Indicator = IndicatorBase
TradeBarIndicator = IndicatorBase
BarIndicator = IndicatorBase


class WindowIndicator(IndicatorBase):
    def __init__(self, name="", period=1):
        super().__init__(name, period)
        self._w = deque(maxlen=int(period))
        self.warm_up_period = int(period)

    def compute_next_value(self, inp):
        self._w.append(inp.value)
        return self.from_window(list(self._w))

    def reset(self):
        super().reset()
        self._w.clear()


def _period_name(cls, period, name):
    return name or f"{cls}({period})"


class SimpleMovingAverage(IndicatorBase):
    def __init__(self, name_or_period=None, period=None):
        name, period = _np(name_or_period, period)
        super().__init__(_period_name("SMA", period, name), period)
        self.warm_up_period = period
        self._w = deque(maxlen=period)
        self._sum = 0.0
        self.rolling_sum = _Holder()

    def compute_next_value(self, inp):
        x = inp.value
        if len(self._w) == self._w.maxlen:
            self._sum -= self._w[0]
        self._w.append(x)
        self._sum += x
        self.rolling_sum.current = IndicatorDataPoint(inp.time, self._sum)
        return self._sum / len(self._w)

    def reset(self):
        super().reset()
        self._w.clear()
        self._sum = 0.0


class _Holder(Pascal):
    def __init__(self):
        self.current = IndicatorDataPoint(None, 0.0)


def _np(a, b):
    """(name, period) from LEAN's two constructor forms: (period) and (name, period)."""
    if isinstance(a, str):
        return a, int(b)
    return None, int(a if a is not None else b)


class ExponentialMovingAverage(IndicatorBase):
    def __init__(self, name_or_period=None, period=None, smoothing_factor=None):
        if isinstance(name_or_period, str):
            name, p = name_or_period, int(period)
        else:
            name, p = None, int(name_or_period)
            if period is not None and smoothing_factor is None and isinstance(period, float) and period < 1:
                smoothing_factor = period
        super().__init__(_period_name("EMA", p, name), p)
        self.k = smoothing_factor if smoothing_factor is not None else 2.0 / (p + 1)
        self.warm_up_period = p

    @staticmethod
    def smoothing_factor_default(period):
        return 2.0 / (period + 1)

    def compute_next_value(self, inp):
        if self.samples == 1:
            return inp.value
        return inp.value * self.k + self.current.value * (1 - self.k)


class WilderMovingAverage(IndicatorBase):
    def __init__(self, name_or_period=None, period=None):
        name, p = _np(name_or_period, period)
        super().__init__(_period_name("WWMA", p, name), p)
        self.warm_up_period = p
        self._sum = 0.0

    def compute_next_value(self, inp):
        n = self.period
        if self.samples <= n:
            self._sum += inp.value
            return self._sum / self.samples
        return (self.current.value * (n - 1) + inp.value) / n

    def reset(self):
        super().reset()
        self._sum = 0.0


class LinearWeightedMovingAverage(WindowIndicator):
    def __init__(self, name_or_period=None, period=None):
        name, p = _np(name_or_period, period)
        super().__init__(_period_name("LWMA", p, name), p)

    def from_window(self, w):
        n = len(w)
        den = n * (n + 1) / 2
        return sum((i + 1) * x for i, x in enumerate(w)) / den


class DoubleExponentialMovingAverage(IndicatorBase):
    def __init__(self, name_or_period=None, period=None):
        name, p = _np(name_or_period, period)
        super().__init__(_period_name("DEMA", p, name), p)
        self._e1, self._e2 = ExponentialMovingAverage(p), ExponentialMovingAverage(p)
        self.warm_up_period = 2 * p - 1

    def compute_next_value(self, inp):
        self._e1.update(inp.time, inp.value)
        self._e2.update(inp.time, self._e1.current.value)
        return 2 * self._e1.current.value - self._e2.current.value


class TripleExponentialMovingAverage(IndicatorBase):
    def __init__(self, name_or_period=None, period=None):
        name, p = _np(name_or_period, period)
        super().__init__(_period_name("TEMA", p, name), p)
        self._e1, self._e2, self._e3 = (ExponentialMovingAverage(p) for _ in range(3))
        self.warm_up_period = 3 * p - 2

    def compute_next_value(self, inp):
        self._e1.update(inp.time, inp.value)
        self._e2.update(inp.time, self._e1.current.value)
        self._e3.update(inp.time, self._e2.current.value)
        return 3 * self._e1.current.value - 3 * self._e2.current.value + self._e3.current.value


class HullMovingAverage(IndicatorBase):
    def __init__(self, name_or_period=None, period=None):
        name, p = _np(name_or_period, period)
        super().__init__(_period_name("HMA", p, name), p)
        self._slow = LinearWeightedMovingAverage(p)
        self._fast = LinearWeightedMovingAverage(max(1, p // 2))
        self._hma = LinearWeightedMovingAverage(max(1, int(math.sqrt(p))))
        self.warm_up_period = p + max(1, int(math.sqrt(p))) - 1

    def compute_next_value(self, inp):
        self._slow.update(inp.time, inp.value)
        self._fast.update(inp.time, inp.value)
        self._hma.update(inp.time, 2 * self._fast.current.value - self._slow.current.value)
        return self._hma.current.value


def moving_average(kind, period, name=None) -> IndicatorBase:
    k = MovingAverageType.SIMPLE if kind is None else int(kind)
    cls = {int(MovingAverageType.SIMPLE): SimpleMovingAverage, int(MovingAverageType.EXPONENTIAL): ExponentialMovingAverage,
           int(MovingAverageType.WILDERS): WilderMovingAverage,
           int(MovingAverageType.LINEAR_WEIGHTED_MOVING_AVERAGE): LinearWeightedMovingAverage,
           int(MovingAverageType.LWMA): LinearWeightedMovingAverage,
           int(MovingAverageType.DOUBLE_EXPONENTIAL): DoubleExponentialMovingAverage,
           int(MovingAverageType.DEMA): DoubleExponentialMovingAverage,
           int(MovingAverageType.TRIPLE_EXPONENTIAL): TripleExponentialMovingAverage,
           int(MovingAverageType.TEMA): TripleExponentialMovingAverage,
           int(MovingAverageType.HULL): HullMovingAverage}.get(k)
    if cls is None:
        raise NotImplementedError(f"MovingAverageType {kind!r} is not implemented")
    return cls(name, period) if name else cls(period)


class Identity(IndicatorBase):
    def __init__(self, name="Identity"):
        super().__init__(name if isinstance(name, str) else "Identity")

    def compute_next_value(self, inp):
        return inp.value


class Delay(WindowIndicator):
    def __init__(self, name_or_period=None, period=None):
        name, p = _np(name_or_period, period)
        super().__init__(_period_name("DELAY", p, name), p + 1)
        self.warm_up_period = p + 1

    def from_window(self, w):
        return w[0] if len(w) == self._w.maxlen else 0.0


class Sum(WindowIndicator):
    def __init__(self, name_or_period=None, period=None):
        name, p = _np(name_or_period, period)
        super().__init__(_period_name("SUM", p, name), p)

    def from_window(self, w):
        return sum(w)


class Variance(WindowIndicator):
    """Population variance over the window (LEAN)."""

    def __init__(self, name_or_period=None, period=None):
        name, p = _np(name_or_period, period)
        super().__init__(_period_name("VAR", p, name), p)

    def from_window(self, w):
        n = len(w)
        m = sum(w) / n
        return max(0.0, sum((x - m) ** 2 for x in w) / n)


class StandardDeviation(Variance):
    def __init__(self, name_or_period=None, period=None):
        name, p = _np(name_or_period, period)
        super().__init__(name or f"STD({p})", p)

    def from_window(self, w):
        return math.sqrt(super().from_window(w))


class MeanAbsoluteDeviation(WindowIndicator):
    def __init__(self, name_or_period=None, period=None):
        name, p = _np(name_or_period, period)
        super().__init__(_period_name("MAD", p, name), p)

    def from_window(self, w):
        m = sum(w) / len(w)
        return sum(abs(x - m) for x in w) / len(w)


class _Extreme(IndicatorBase):
    """MAX / MIN: of bar highs / lows when fed bars, of the value otherwise; periods_since_* as LEAN."""

    def __init__(self, name, period, hi: bool):
        super().__init__(name, period)
        self._w = deque(maxlen=int(period))
        self._hi = hi
        self.warm_up_period = int(period)
        self.periods_since_maximum = self.periods_since_minimum = 0

    def compute_next_value(self, inp):
        x = (inp.high if self._hi else inp.low) if isinstance(inp, TradeBar) else inp.value
        self._w.append(x)
        w = list(self._w)
        v = max(w) if self._hi else min(w)
        since = w[::-1].index(v)  # sessions since the latest occurrence of the extreme
        if self._hi:
            self.periods_since_maximum = since
        else:
            self.periods_since_minimum = since
        return v

    def reset(self):
        super().reset()
        self._w.clear()


class Maximum(_Extreme):
    def __init__(self, name_or_period=None, period=None):
        name, p = _np(name_or_period, period)
        super().__init__(_period_name("MAX", p, name), p, True)


class Minimum(_Extreme):
    def __init__(self, name_or_period=None, period=None):
        name, p = _np(name_or_period, period)
        super().__init__(_period_name("MIN", p, name), p, False)


class _Lagged(IndicatorBase):
    def __init__(self, name, period):
        super().__init__(name, period)
        self._w = deque(maxlen=int(period) + 1)
        self.warm_up_period = int(period) + 1

    def compute_next_value(self, inp):
        self._w.append(inp.value)
        if len(self._w) <= self.period:
            return 0.0 if not isinstance(self, Momentum) else inp.value - self._w[0]
        return self.f(inp.value, self._w[0])

    def reset(self):
        super().reset()
        self._w.clear()


class Momentum(_Lagged):
    def __init__(self, name_or_period=None, period=None):
        name, p = _np(name_or_period, period)
        super().__init__(_period_name("MOM", p, name), p)

    def f(self, x, x0):
        return x - x0


class RateOfChange(_Lagged):
    def __init__(self, name_or_period=None, period=None):
        name, p = _np(name_or_period, period)
        super().__init__(_period_name("ROC", p, name), p)

    def f(self, x, x0):
        return (x - x0) / x0 if x0 else 0.0


class RateOfChangePercent(RateOfChange):
    def __init__(self, name_or_period=None, period=None):
        name, p = _np(name_or_period, period)
        super().__init__(name or f"ROCP({p})", p)

    def f(self, x, x0):
        return 100.0 * (x - x0) / x0 if x0 else 0.0


class MomentumPercent(RateOfChangePercent):
    def __init__(self, name_or_period=None, period=None):
        name, p = _np(name_or_period, period)
        super().__init__(name or f"MOMP({p})", p)


class LogReturn(_Lagged):
    def __init__(self, name_or_period=None, period=None):
        name, p = _np(name_or_period, period)
        super().__init__(_period_name("LOGR", p, name), p)

    def f(self, x, x0):
        return math.log(x / x0) if x0 > 0 and x > 0 else 0.0


class RelativeStrengthIndex(IndicatorBase):
    def __init__(self, name_or_period=None, period=None, moving_average_type=None):
        if isinstance(name_or_period, str):
            name, p, mat = name_or_period, int(period), moving_average_type
        else:
            name, p = None, int(name_or_period)
            mat = moving_average_type if moving_average_type is not None else period if period is not None else None
        mat = MovingAverageType.WILDERS if mat is None else mat
        super().__init__(_period_name("RSI", p, name), p)
        self.moving_average_type = mat
        self.average_gain = moving_average(mat, p)
        self.average_loss = moving_average(mat, p)
        self._prev = None
        self.warm_up_period = p + 1

    def compute_next_value(self, inp):
        if self._prev is not None:
            d = inp.value - self._prev
            self.average_gain.update(inp.time, max(d, 0.0))
            self.average_loss.update(inp.time, max(-d, 0.0))
        self._prev = inp.value
        if self.average_loss.samples == 0:
            return 0.0
        loss = self.average_loss.current.value
        if loss == 0:
            return 100.0
        rs = self.average_gain.current.value / loss
        return 100.0 - 100.0 / (1 + rs)

    @property
    def is_ready(self):
        return self.average_gain.is_ready

    def reset(self):
        super().reset()
        self._prev = None


class MovingAverageConvergenceDivergence(IndicatorBase):
    def __init__(self, *args, **kw):
        a = list(args)
        name = a.pop(0) if a and isinstance(a[0], str) else kw.pop("name", None)
        fast = int(a.pop(0)) if a else int(kw.pop("fast_period", 12))
        slow = int(a.pop(0)) if a else int(kw.pop("slow_period", 26))
        sig = int(a.pop(0)) if a else int(kw.pop("signal_period", 9))
        mat = a.pop(0) if a else kw.pop("type", kw.pop("moving_average_type", MovingAverageType.EXPONENTIAL))
        super().__init__(name or f"MACD({fast},{slow},{sig})", slow)
        self.fast = moving_average(mat, fast)
        self.slow = moving_average(mat, slow)
        self.signal = moving_average(mat, sig)
        self.histogram = Identity("histogram")
        self.warm_up_period = slow + sig - 1

    def compute_next_value(self, inp):
        self.fast.update(inp.time, inp.value)
        self.slow.update(inp.time, inp.value)
        macd = self.fast.current.value - self.slow.current.value
        if self.slow.is_ready:
            self.signal.update(inp.time, macd)
        self.histogram.update(inp.time, macd - self.signal.current.value)
        return macd

    @property
    def is_ready(self):
        return self.signal.is_ready


class BollingerBands(IndicatorBase):
    def __init__(self, *args, **kw):
        a = list(args)
        name = a.pop(0) if a and isinstance(a[0], str) else None
        period = int(a.pop(0)) if a else int(kw.get("period", 20))
        k = float(a.pop(0)) if a else float(kw.get("k", 2.0))
        mat = a.pop(0) if a else kw.get("moving_average_type", MovingAverageType.SIMPLE)
        super().__init__(name or f"BB({period},{k:g})", period)
        self.k = k
        self.middle_band = moving_average(mat, period)
        self.standard_deviation = StandardDeviation(period)
        self.upper_band, self.lower_band = Identity("upper"), Identity("lower")
        self.band_width, self.percent_b, self.price = Identity("bandwidth"), Identity("%b"), Identity("price")
        self.warm_up_period = period

    def compute_next_value(self, inp):
        self.middle_band.update(inp.time, inp.value)
        self.standard_deviation.update(inp.time, inp.value)
        m, s = self.middle_band.current.value, self.standard_deviation.current.value
        up, lo = m + self.k * s, m - self.k * s
        self.upper_band.update(inp.time, up)
        self.lower_band.update(inp.time, lo)
        self.band_width.update(inp.time, (up - lo) / m if m else 0.0)
        self.percent_b.update(inp.time, (inp.value - lo) / (up - lo) if up != lo else 0.0)
        self.price.update(inp.time, inp.value)
        return m


class _BarIndicator(IndicatorBase):
    """Needs bars (high/low/close); a bare number is treated as a flat bar."""

    @staticmethod
    def _bar(inp):
        if isinstance(inp, TradeBar):
            return inp
        v = inp.value
        b = TradeBar(inp.time, inp.symbol, v, v, v, v, 0)
        return b


class TrueRange(_BarIndicator):
    def __init__(self, name="TR"):
        super().__init__(name if isinstance(name, str) else "TR")
        self._pc = None

    def compute_next_value(self, inp):
        b = self._bar(inp)
        tr = b.high - b.low if self._pc is None else max(b.high - b.low, abs(b.high - self._pc), abs(b.low - self._pc))
        self._pc = b.close
        return tr

    def reset(self):
        super().reset()
        self._pc = None


class AverageTrueRange(_BarIndicator):
    def __init__(self, name_or_period=None, period=None, moving_average_type=None):
        if isinstance(name_or_period, str):
            name, p, mat = name_or_period, int(period), moving_average_type
        else:
            name, p, mat = None, int(name_or_period), (moving_average_type if moving_average_type is not None else period)
        mat = MovingAverageType.WILDERS if mat is None else mat
        super().__init__(_period_name("ATR", p, name), p)
        self.true_range = TrueRange()
        self._ma = moving_average(mat, p)
        self.warm_up_period = p

    def compute_next_value(self, inp):
        self.true_range.update(self._bar(inp))
        self._ma.update(inp.time, self.true_range.current.value)
        return self._ma.current.value

    @property
    def is_ready(self):
        return self._ma.is_ready


class Stochastic(_BarIndicator):
    def __init__(self, *args):
        a = list(args)
        name = a.pop(0) if a and isinstance(a[0], str) else None
        period = int(a.pop(0)) if a else 14
        kp = int(a.pop(0)) if a else 3
        dp = int(a.pop(0)) if a else 3
        super().__init__(name or f"STO({period},{kp},{dp})", period)
        self._max, self._min = Maximum(period), Minimum(period)
        self.fast_stoch = Identity("FastStoch")
        self.stoch_k = SimpleMovingAverage(kp)
        self.stoch_d = SimpleMovingAverage(dp)
        self.warm_up_period = period + kp + dp - 2

    def compute_next_value(self, inp):
        b = self._bar(inp)
        self._max.update(TradeBar(b.time, b.symbol, b.high, b.high, b.high, b.high, 0))
        self._min.update(TradeBar(b.time, b.symbol, b.low, b.low, b.low, b.low, 0))
        den = self._max.current.value - self._min.current.value
        fast = 0.0 if den == 0 else 100.0 * (b.close - self._min.current.value) / den
        self.fast_stoch.update(b.time, fast)
        self.stoch_k.update(b.time, fast)
        self.stoch_d.update(b.time, self.stoch_k.current.value)
        return fast

    @property
    def is_ready(self):
        return self.samples >= self.warm_up_period


class WilliamsPercentR(_BarIndicator):
    def __init__(self, name_or_period=None, period=None):
        name, p = _np(name_or_period, period)
        super().__init__(_period_name("WILR", p, name), p)
        self._max, self._min = Maximum(p), Minimum(p)
        self.warm_up_period = p

    def compute_next_value(self, inp):
        b = self._bar(inp)
        self._max.update(b)
        self._min.update(b)
        hi, lo = self._max.current.value, self._min.current.value
        return 0.0 if hi == lo else -100.0 * (hi - b.close) / (hi - lo)


class CommodityChannelIndex(_BarIndicator):
    def __init__(self, name_or_period=None, period=None, moving_average_type=None):
        name, p = _np(name_or_period, period)
        super().__init__(_period_name("CCI", p, name), p)
        self._w = deque(maxlen=p)
        self.warm_up_period = p

    def compute_next_value(self, inp):
        b = self._bar(inp)
        tp = (b.high + b.low + b.close) / 3
        self._w.append(tp)
        w = list(self._w)
        m = sum(w) / len(w)
        md = sum(abs(x - m) for x in w) / len(w)
        return 0.0 if md == 0 else (tp - m) / (0.015 * md)


class AverageDirectionalIndex(_BarIndicator):
    def __init__(self, name_or_period=None, period=None):
        name, p = _np(name_or_period, period)
        super().__init__(_period_name("ADX", p, name), p)
        self._prev = None
        self._tr = self._pdm = self._mdm = None
        self._n = 0
        self._dx_sum = 0.0
        self._adx = None
        self._dxn = 0
        self.positive_directional_index = Identity("+DI")
        self.negative_directional_index = Identity("-DI")
        self.warm_up_period = 2 * p

    def compute_next_value(self, inp):
        b = self._bar(inp)
        p = self.period
        if self._prev is None:
            self._prev = b
            return 0.0
        pb = self._prev
        self._prev = b
        tr = max(b.high - b.low, abs(b.high - pb.close), abs(b.low - pb.close))
        up, dn = b.high - pb.high, pb.low - b.low
        pdm = up if up > dn and up > 0 else 0.0
        mdm = dn if dn > up and dn > 0 else 0.0
        self._n += 1
        if self._n <= p:
            self._tr = (self._tr or 0.0) + tr
            self._pdm = (self._pdm or 0.0) + pdm
            self._mdm = (self._mdm or 0.0) + mdm
            if self._n < p:
                return 0.0
        else:
            self._tr = self._tr - self._tr / p + tr
            self._pdm = self._pdm - self._pdm / p + pdm
            self._mdm = self._mdm - self._mdm / p + mdm
        pdi = 100 * self._pdm / self._tr if self._tr else 0.0
        mdi = 100 * self._mdm / self._tr if self._tr else 0.0
        self.positive_directional_index.update(b.time, pdi)
        self.negative_directional_index.update(b.time, mdi)
        dx = 100 * abs(pdi - mdi) / (pdi + mdi) if (pdi + mdi) else 0.0
        self._dxn += 1
        if self._adx is None:
            self._dx_sum += dx
            if self._dxn < p:
                return self._dx_sum / self._dxn
            self._adx = self._dx_sum / p
        else:
            self._adx = (self._adx * (p - 1) + dx) / p
        return self._adx


class AroonOscillator(_BarIndicator):
    def __init__(self, *args):
        a = list(args)
        name = a.pop(0) if a and isinstance(a[0], str) else None
        up = int(a.pop(0)) if a else 25
        down = int(a.pop(0)) if a else up
        super().__init__(name or f"AROON({up},{down})", max(up, down))
        self._hw, self._lw = deque(maxlen=up + 1), deque(maxlen=down + 1)
        self._up, self._down = up, down
        self.aroon_up, self.aroon_down = Identity("AroonUp"), Identity("AroonDown")
        self.warm_up_period = max(up, down) + 1

    def compute_next_value(self, inp):
        b = self._bar(inp)
        self._hw.append(b.high)
        self._lw.append(b.low)
        hw, lw = list(self._hw), list(self._lw)
        since_hi = len(hw) - 1 - max(range(len(hw)), key=lambda i: (hw[i], i))
        since_lo = len(lw) - 1 - min(range(len(lw)), key=lambda i: (lw[i], -i))
        up = 100.0 * (self._up - since_hi) / self._up
        dn = 100.0 * (self._down - since_lo) / self._down
        self.aroon_up.update(b.time, up)
        self.aroon_down.update(b.time, dn)
        return up - dn


class DonchianChannel(_BarIndicator):
    def __init__(self, name_or_period=None, period=None, lower_period=None):
        name, p = _np(name_or_period, period)
        super().__init__(_period_name("DCH", p, name), p)
        self.upper_band, self.lower_band = Maximum(p), Minimum(lower_period or p)
        self.warm_up_period = max(p, lower_period or p)

    def compute_next_value(self, inp):
        b = self._bar(inp)
        self.upper_band.update(b)
        self.lower_band.update(b)
        return (self.upper_band.current.value + self.lower_band.current.value) / 2


class KeltnerChannels(_BarIndicator):
    def __init__(self, *args):
        a = list(args)
        name = a.pop(0) if a and isinstance(a[0], str) else None
        p = int(a.pop(0)) if a else 20
        k = float(a.pop(0)) if a else 1.5
        mat = a.pop(0) if a else MovingAverageType.SIMPLE
        super().__init__(name or f"KCH({p},{k:g})", p)
        self.k = k
        self.middle_band = moving_average(mat, p)
        self.average_true_range = AverageTrueRange(p, mat)
        self.upper_band, self.lower_band = Identity("upper"), Identity("lower")
        self.warm_up_period = p

    def compute_next_value(self, inp):
        b = self._bar(inp)
        self.middle_band.update(b.time, b.close)
        self.average_true_range.update(b)
        m, a = self.middle_band.current.value, self.average_true_range.current.value
        self.upper_band.update(b.time, m + self.k * a)
        self.lower_band.update(b.time, m - self.k * a)
        return m


class OnBalanceVolume(_BarIndicator):
    def __init__(self, name="OBV"):
        super().__init__(name if isinstance(name, str) else "OBV")
        self._pc = None

    def compute_next_value(self, inp):
        b = self._bar(inp)
        if self._pc is None:
            v = b.volume
        elif b.close > self._pc:
            v = self.current.value + b.volume
        elif b.close < self._pc:
            v = self.current.value - b.volume
        else:
            v = self.current.value
        self._pc = b.close
        return v


class AccumulationDistribution(_BarIndicator):
    def __init__(self, name="AD"):
        super().__init__(name if isinstance(name, str) else "AD")

    def compute_next_value(self, inp):
        b = self._bar(inp)
        rng = b.high - b.low
        mfm = 0.0 if rng == 0 else ((b.close - b.low) - (b.high - b.close)) / rng
        return self.current.value + mfm * b.volume


class VolumeWeightedAveragePriceIndicator(_BarIndicator):
    """Rolling VWAP over n bars of the typical price (daily bars: no intraday VWAP)."""

    def __init__(self, name_or_period=None, period=None):
        if name_or_period is None and period is None:
            name_or_period = 1
        name, p = _np(name_or_period, period)
        super().__init__(_period_name("VWAP", p, name), p)
        self._w = deque(maxlen=p)
        self.warm_up_period = p

    def compute_next_value(self, inp):
        b = self._bar(inp)
        tp = (b.high + b.low + b.close) / 3
        self._w.append((tp, b.volume))
        vol = sum(v for _, v in self._w)
        return sum(t * v for t, v in self._w) / vol if vol else tp


IntradayVwap = VolumeWeightedAveragePriceIndicator


class AbsolutePriceOscillator(IndicatorBase):
    def __init__(self, *args):
        a = list(args)
        name = a.pop(0) if a and isinstance(a[0], str) else None
        fast, slow = int(a.pop(0)), int(a.pop(0))
        mat = a.pop(0) if a else MovingAverageType.SIMPLE
        super().__init__(name or f"APO({fast},{slow})", slow)
        self.fast, self.slow = moving_average(mat, fast), moving_average(mat, slow)
        self.warm_up_period = slow

    def compute_next_value(self, inp):
        self.fast.update(inp.time, inp.value)
        self.slow.update(inp.time, inp.value)
        return self.f(self.fast.current.value, self.slow.current.value)

    def f(self, a, b):
        return a - b


class PercentagePriceOscillator(AbsolutePriceOscillator):
    def f(self, a, b):
        return 100.0 * (a - b) / b if b else 0.0


class RegressionChannel(IndicatorBase):
    def __init__(self, *args):
        a = list(args)
        name = a.pop(0) if a and isinstance(a[0], str) else None
        p = int(a.pop(0)) if a else 20
        k = float(a.pop(0)) if a else 2.0
        super().__init__(name or f"RC({p},{k:g})", p)
        self.k = k
        self._w = deque(maxlen=p)
        self.linear_regression, self.upper_channel, self.lower_channel = Identity("LR"), Identity("upper"), Identity("lower")
        self.slope, self.intercept = Identity("slope"), Identity("intercept")
        self.warm_up_period = p

    def compute_next_value(self, inp):
        self._w.append(inp.value)
        ys = list(self._w)
        n = len(ys)
        xm = (n - 1) / 2
        ym = sum(ys) / n
        sxx = sum((i - xm) ** 2 for i in range(n)) or 1.0
        b = sum((i - xm) * (y - ym) for i, y in enumerate(ys)) / sxx
        a = ym - b * xm
        line = a + b * (n - 1)
        resid = [y - (a + b * i) for i, y in enumerate(ys)]
        sd = math.sqrt(sum(r * r for r in resid) / n)
        self.slope.update(inp.time, b)
        self.intercept.update(inp.time, a)
        self.linear_regression.update(inp.time, line)
        self.upper_channel.update(inp.time, line + self.k * sd)
        self.lower_channel.update(inp.time, line - self.k * sd)
        return line


LeastSquaresMovingAverage = RegressionChannel


class _TwoSeries(IndicatorBase):
    """Beta / correlation of a target vs a reference symbol over n returns (updated with bars of either symbol)."""

    def __init__(self, name, target, reference, period):
        super().__init__(name, period)
        self.target, self.reference = str(target).upper(), str(reference).upper()
        self._last = {}
        self._pending = {}
        self._rets = deque(maxlen=int(period))
        self.warm_up_period = int(period) + 1

    def compute_next_value(self, inp):
        sym = str(getattr(inp, "symbol", "") or "").upper()
        t = getattr(inp, "end_time", None) or inp.time
        self._pending[sym] = (t, inp.value)
        if self.target in self._pending and self.reference in self._pending \
                and self._pending[self.target][0] == self._pending[self.reference][0]:
            vt, vr = self._pending[self.target][1], self._pending[self.reference][1]
            if self.target in self._last:
                lt, lr = self._last[self.target], self._last[self.reference]
                if lt and lr:
                    self._rets.append((vt / lt - 1, vr / lr - 1))
            self._last = {self.target: vt, self.reference: vr}
            self._pending = {}
        if len(self._rets) < 2:
            return self.current.value
        return self.stat(list(self._rets))

    @property
    def is_ready(self):
        return len(self._rets) >= self.period


class Beta(_TwoSeries):
    def __init__(self, name, target, reference, period):
        super().__init__(name, target, reference, period)

    def stat(self, pairs):
        xs, ys = [p[1] for p in pairs], [p[0] for p in pairs]
        mx, my = sum(xs) / len(xs), sum(ys) / len(ys)
        vx = sum((x - mx) ** 2 for x in xs)
        return 0.0 if vx == 0 else sum((x - mx) * (y - my) for x, y in zip(xs, ys)) / vx


class Correlation(_TwoSeries):
    def __init__(self, name, target, reference, period, correlation_type=None):
        super().__init__(name, target, reference, period)

    def stat(self, pairs):
        xs, ys = [p[1] for p in pairs], [p[0] for p in pairs]
        mx, my = sum(xs) / len(xs), sum(ys) / len(ys)
        vx = sum((x - mx) ** 2 for x in xs)
        vy = sum((y - my) ** 2 for y in ys)
        return 0.0 if vx == 0 or vy == 0 else sum((x - mx) * (y - my) for x, y in zip(xs, ys)) / math.sqrt(vx * vy)


class CompositeIndicator(IndicatorBase):
    """f(left, right) recomputed whenever either side updates (once both have values)."""

    def __init__(self, *args):
        a = list(args)
        name = a.pop(0) if a and isinstance(a[0], str) else None
        self.left, self.right, self._f = a[0], a[1], a[2]
        super().__init__(name or f"COMPOSITE({getattr(self.left, 'name', '?')},{getattr(self.right, 'name', '?')})")
        for side in (self.left, self.right):
            if isinstance(side, IndicatorBase):
                side.updated += self._on
        self.left, self.right = a[0], a[1]

    def _val(self, x):
        return x.current.value if isinstance(x, IndicatorBase) else float(x)

    def _ready(self, x):
        return x.samples > 0 if isinstance(x, IndicatorBase) else True

    def _on(self, sender, point):
        if self._ready(self.left) and self._ready(self.right):
            self.samples += 1
            self._set(point.time, self._f(self._val(self.left), self._val(self.right)))

    @property
    def is_ready(self):
        return all(x.is_ready for x in (self.left, self.right) if isinstance(x, IndicatorBase))

    def compute_next_value(self, inp):
        return self._f(self._val(self.left), self._val(self.right))


class FunctionalIndicator(IndicatorBase):
    def __init__(self, name, compute, is_ready=None, reset=None):
        super().__init__(name)
        self._compute, self._ready, self._reset = compute, is_ready, reset

    def compute_next_value(self, inp):
        return self._compute(inp)

    @property
    def is_ready(self):
        return self._ready(self) if self._ready else self.samples > 0


class PythonIndicator(IndicatorBase):
    """Base for user indicators: subclasses implement update(input) -> bool and keep self.value; current.value reads it."""

    value = 0.0  # plain attribute here (shadows IndicatorBase.value): the user's update() assigns self.value
    samples = 0
    warm_up_period = 0

    def __init__(self, *args, **kw):
        super().__init__(args[0] if args and isinstance(args[0], str) else type(self).__name__)

    @property
    def current(self):
        v = self.__dict__.get("value", self.__dict__.get("Value", 0.0))
        try:
            v = float(v or 0.0)
        except (TypeError, ValueError):
            v = 0.0
        return IndicatorDataPoint(self.__dict__.get("time"), v)

    @current.setter
    def current(self, v):
        pass

    @property
    def previous(self):
        w = self.__dict__.get("window")
        return w[1] if w is not None and w.count > 1 else IndicatorDataPoint(None, 0.0)

    @previous.setter
    def previous(self, v):
        pass

    @property
    def is_ready(self):
        ready = self.__dict__.get("_is_ready_flag")
        return bool(ready) if ready is not None else self.samples > 0

    @is_ready.setter
    def is_ready(self, v):
        self.__dict__["_is_ready_flag"] = bool(v)


def _user_update(ind):
    for name in ("update", "Update"):
        f = getattr(type(ind), name, None)
        if f is not None and f is not IndicatorBase.update:
            return getattr(ind, name)
    return None


def drive(ind, data_point):
    """Feed one input to an indicator: user indicators (PythonIndicator subclasses, or any class with update /
    Update) get their own update(input); for PythonIndicators the returned bool is kept as the ready flag. Engine
    indicators get the normal update."""
    f = _user_update(ind)
    if f is None:
        return ind.update(data_point)
    d = ind.__dict__
    d.setdefault("window", RollingWindow(2))
    d.setdefault("updated", EventHandler())
    d.setdefault("samples", 0)
    r = f(data_point)
    d["samples"] = d.get("samples", 0) + 1
    if isinstance(ind, PythonIndicator):
        if isinstance(r, bool):
            d["_is_ready_flag"] = r
        cur = ind.current
        d["window"].add(cur)
        d["updated"](ind, cur)
    return r


class IndicatorExtensions:
    """IndicatorExtensions.of / plus / minus / times / over / sma / ema / max / min / weighted_by (both spellings)."""

    @staticmethod
    def of(second, first, wait_for_first_to_ready=True):
        def on(sender, point):
            if wait_for_first_to_ready and not first.is_ready:
                return
            drive(second, IndicatorDataPoint(point.time, point.value))
        first.updated += on
        return second

    @staticmethod
    def plus(left, right, name=None):
        return CompositeIndicator(name, left, right, lambda a, b: a + b) if name else CompositeIndicator(left, right, lambda a, b: a + b)

    @staticmethod
    def minus(left, right, name=None):
        return CompositeIndicator(name, left, right, lambda a, b: a - b) if name else CompositeIndicator(left, right, lambda a, b: a - b)

    @staticmethod
    def times(left, right, name=None):
        return CompositeIndicator(name, left, right, lambda a, b: a * b) if name else CompositeIndicator(left, right, lambda a, b: a * b)

    @staticmethod
    def over(left, right, name=None):
        f = (lambda a, b: a / b if b else 0.0)
        return CompositeIndicator(name, left, right, f) if name else CompositeIndicator(left, right, f)

    @staticmethod
    def sma(indicator, period, wait_for_first_to_ready=True):
        return IndicatorExtensions.of(SimpleMovingAverage(f"SMA{period}_Of_{indicator.name}", period), indicator, wait_for_first_to_ready)

    @staticmethod
    def ema(indicator, period, smoothing_factor=None, wait_for_first_to_ready=True):
        return IndicatorExtensions.of(ExponentialMovingAverage(f"EMA{period}_Of_{indicator.name}", period, smoothing_factor),
                                      indicator, wait_for_first_to_ready)

    @staticmethod
    def max(indicator, period, wait_for_first_to_ready=True):
        return IndicatorExtensions.of(Maximum(f"MAX{period}_Of_{indicator.name}", period), indicator, wait_for_first_to_ready)

    @staticmethod
    def min(indicator, period, wait_for_first_to_ready=True):
        return IndicatorExtensions.of(Minimum(f"MIN{period}_Of_{indicator.name}", period), indicator, wait_for_first_to_ready)

    # PascalCase
    Of, Plus, Minus, Times, Over = of, plus, minus, times, over
    SMA, EMA, MAX, MIN = sma, ema, max, min


# LEAN class-name aliases
SMA = SimpleMovingAverage
EMA = ExponentialMovingAverage
RSI = RelativeStrengthIndex
MACD = MovingAverageConvergenceDivergence
BB = BollingerBands
ATR = AverageTrueRange
STO = Stochastic
ROC = RateOfChange
ROCP = RateOfChangePercent
MOM = Momentum
MOMP = MomentumPercent
WILR = WilliamsPercentR
CCI = CommodityChannelIndex
ADX = AverageDirectionalIndex
STD = StandardDeviation
LOGR = LogReturn
LWMA = LinearWeightedMovingAverage
DEMA = DoubleExponentialMovingAverage
TEMA = TripleExponentialMovingAverage
HMA = HullMovingAverage
AROON = AroonOscillator
DCH = DonchianChannel
KCH = KeltnerChannels
OBV = OnBalanceVolume
AD = AccumulationDistribution
VWAP = VolumeWeightedAveragePriceIndicator
APO = AbsolutePriceOscillator
PPO = PercentagePriceOscillator
RC = RegressionChannel
MAX = Maximum
MIN = Minimum
