"""The `AlgorithmImports` namespace: what `from AlgorithmImports import *` gives a strategy file.

LEAN's module re-exports the engine types plus datetime, math, numpy (np) and pandas (pd). Here np is the stdlib
stand-in in mininp.py and there is no pd (history() returns frame.Frame, a pandas look-alike). The engine's runner
also serves `Alphas.*`, `Portfolio.*`, `Execution.*`, `Risk.*`, `Selection.*`, `QuantConnect.*`, `System.*` and `clr`
imports from this same namespace, so LEAN's model import lines resolve to the classes implemented here.
"""

import json  # noqa: F401
import math  # noqa: F401
import random  # noqa: F401
import statistics  # noqa: F401
from collections import deque, defaultdict, OrderedDict  # noqa: F401
from datetime import date, datetime, time, timedelta, timezone  # noqa: F401
from enum import Enum  # noqa: F401
from typing import Any, Callable, Dict, Iterable, Optional, Tuple, Union  # noqa: F401

from . import mininp as np  # noqa: F401
from .algorithm import (AlgorithmSettings, CandlestickSeries, Chart, ObjectStore, QCAlgorithm, Series)  # noqa: F401
from .consolidators import *  # noqa: F401,F403
from .consolidators import Calendar, CalendarInfo  # noqa: F401
from .data import (Bar, BaseData, Dividend, QuoteBar, QuoteBars, RollingWindow, Slice, Split, Tick, TradeBar,  # noqa: F401
                   TradeBars)
from .enums import *  # noqa: F401,F403
from .enums import Currencies, Market  # noqa: F401
from .frame import DataFrame, Frame  # noqa: F401
from .framework import *  # noqa: F401,F403
from .framework import (Insight, InsightCollection, InsightManager, InsightScore, PortfolioTarget,  # noqa: F401
                        PortfolioTargetCollection, SecurityChanges, UniverseSettings, resolution_span)
from .indicators import *  # noqa: F401,F403
from .indicators import (EventHandler, IndicatorBase, IndicatorDataPoint, IndicatorExtensions,  # noqa: F401
                         PythonIndicator)
from .orders import *  # noqa: F401,F403
from .orders import (CashAmount, OrderFee, OrderFeeParameters, OrderTicket, UpdateOrderFields)  # noqa: F401
from .scheduling import DateRules, ScheduledEvent, ScheduleManager, TimeRules  # noqa: F401
from .securities import (Cash, CashBook, Exchange, Holding, Portfolio, Security, SecurityHolding,  # noqa: F401
                         SecurityManager, SecurityPortfolioManager, SymbolProperties)
from .symbols import SecurityIdentifier, Symbol, UnsupportedData  # noqa: F401
from .fundamentals import (CoarseFundamental, FineFundamental, Fundamental, MorningstarSectorCode,  # noqa: F401
                           MultiPeriodField)
from .universes import (CoarseFundamentalUniverseSelectionModel, EmaCrossUniverseSelectionModel,  # noqa: F401
                        ETFConstituentData, ETFConstituentsUniverseSelectionModel, FineFundamentalUniverseSelectionModel,
                        FundamentalUniverseSelectionModel, QC500UniverseSelectionModel, Universe)

QCAlgorithmFramework = QCAlgorithm


class FundamentalUniverse:
    """FundamentalUniverse.usa(selector) → a fundamental universe on the US100 pool."""

    @staticmethod
    def usa(selector, universe_settings=None):
        from .universes import CoarseUniverse
        return CoarseUniverse(selector, pool="US100")

    USA = usa
Equity = Forex = Crypto = Index = Security


class List(list):
    """.NET List[T]() as LEAN examples use it (List[Symbol]() then .add / .Add / .count)."""

    def __class_getitem__(cls, item):
        return cls

    def add(self, x):
        self.append(x)

    Add = add

    @property
    def count(self):
        return len(self)

    Count = count

    def contains(self, x):
        return x in self

    Contains = contains


class Time:
    ONE_DAY = timedelta(days=1)
    ONE_HOUR = timedelta(hours=1)
    ONE_MINUTE = timedelta(minutes=1)
    ONE_SECOND = timedelta(seconds=1)
    ONE_YEAR = timedelta(days=365)
    MAX_TIME_SPAN = timedelta(days=36500)
    END_OF_TIME = datetime(2100, 1, 1)
    BEGINNING_OF_TIME = datetime(1998, 1, 2)
    OneDay, OneHour, OneMinute, OneSecond = ONE_DAY, ONE_HOUR, ONE_MINUTE, ONE_SECOND

    @staticmethod
    def multiply(span, n):
        return span * n

    Multiply = multiply

    @staticmethod
    def max(a, b):
        return max(a, b)

    @staticmethod
    def each_trading_day(securities, start, end):
        d = start
        while d <= end:
            if d.weekday() < 5:
                yield d
            d += timedelta(days=1)


class Extensions:
    @staticmethod
    def to_time_span(resolution):
        return resolution_span(resolution)

    ToTimeSpan = to_time_span

    @staticmethod
    def to_lower(s):
        return str(s).lower()


class BrokerageModel:
    def __init__(self, account_type=None, *a, **k):
        self.account_type = account_type if account_type is not None else AccountType.MARGIN  # noqa: F405
        self.required_free_buying_power_percent = 0.0

    def get_leverage(self, security):
        return 2.0

    def get_fee_model(self, security):
        return FeeModel()  # noqa: F405


DefaultBrokerageModel = InteractiveBrokersBrokerageModel = AlpacaBrokerageModel = BinanceBrokerageModel = \
    CoinbaseBrokerageModel = GDAXBrokerageModel = OandaBrokerageModel = BitfinexBrokerageModel = BrokerageModel


class FuncSecuritySeeder:
    def __init__(self, f=None):
        self.f = f

    def seed_security(self, security):
        return True


class BrokerageModelSecurityInitializer:
    def __init__(self, model=None, seeder=None):
        self.model, self.seeder = model, seeder

    def initialize(self, security):
        pass


SecuritySeeder = FuncSecuritySeeder


class PythonData(BaseData):
    """Custom data base class: subclassing works, subscribing (add_data) does not."""

    def get_source(self, *a):
        raise UnsupportedData("custom data feeds are not supported")


class PythonQuandl(PythonData):
    pass


class SubscriptionDataSource:
    def __init__(self, *a, **k):
        raise UnsupportedData("custom data feeds are not supported")


class Globals:
    data_folder = ""
    DataFolder = ""


class Futures:
    def __getattr__(self, n):
        raise UnsupportedData("futures are not supported")


class BrokerageMessageEvent:
    def __init__(self, type_=None, code="", message=""):
        self.type, self.code, self.message = type_, code, message


def clr_add_reference(*a):
    return None


AddReference = clr_add_reference


class TimeSpan:
    """.NET TimeSpan factory methods (return timedelta)."""

    @staticmethod
    def from_days(n):
        return timedelta(days=n)

    @staticmethod
    def from_hours(n):
        return timedelta(hours=n)

    @staticmethod
    def from_minutes(n):
        return timedelta(minutes=n)

    @staticmethod
    def from_seconds(n):
        return timedelta(seconds=n)

    @staticmethod
    def from_milliseconds(n):
        return timedelta(milliseconds=n)

    FromDays, FromHours, FromMinutes, FromSeconds = from_days, from_hours, from_minutes, from_seconds
    ZERO = Zero = timedelta(0)


def DateTime(*a):  # noqa: N802 - .NET name
    return datetime(*a)


class TimeZones:
    UTC = Utc = "UTC"
    NEW_YORK = NewYork = "America/New_York"
    CHICAGO = Chicago = "America/Chicago"
    LONDON = London = "Europe/London"
    SAO_PAULO = SaoPaulo = "America/Sao_Paulo"
    TOKYO = Tokyo = "Asia/Tokyo"
    HONG_KONG = HongKong = "Asia/Hong_Kong"
    KOLKATA = Kolkata = "Asia/Kolkata"


class _MathMeta(type):
    def __getattr__(cls, name):
        n = name.lower()
        if n == "max":
            return max
        if n == "min":
            return min
        if n == "abs":
            return abs
        if n == "round":
            return round
        if hasattr(math, n):
            return getattr(math, n)
        raise AttributeError(f"Math.{name}")


class Math(metaclass=_MathMeta):
    """.NET System.Math (Math.Sin, Math.Max …) on Python's math."""


class Random(random.Random):
    """.NET System.Random: next(), next(max), next(min, max), next_double()."""

    def next(self, a=None, b=None):
        if a is None:
            return self.randrange(0, 2 ** 31 - 1)
        if b is None:
            return self.randrange(0, a)
        return self.randrange(a, b)

    def next_double(self):
        return self.random()

    Next, NextDouble = next, next_double


class SymbolCache:
    @staticmethod
    def get_symbol(ticker):
        return Symbol(ticker)

    @staticmethod
    def try_get_symbol(ticker, symbol=None):
        return True, Symbol(ticker)

    @staticmethod
    def set(ticker, symbol):
        pass

    GetSymbol, TryGetSymbol = get_symbol, try_get_symbol


Delistings = Dividends = Splits = SymbolChangedEvents = OptionChains = FuturesChains = Ticks = dict
Delisting = SymbolChangedEvent = BaseData
