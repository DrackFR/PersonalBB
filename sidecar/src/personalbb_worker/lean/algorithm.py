"""QCAlgorithm: the API a LEAN Python algorithm programs against (snake_case, with PascalCase through naming.Pascal).

The class holds the algorithm's state (securities, portfolio, indicators, charts, logs, framework models) and hands
orders and data requests to the backtest engine (engine.Backtest, reachable as self._bt). Calls that need data or
models PersonalBB does not have (options, futures, fundamentals, custom data, downloads) raise with a message that
says so — the catalogue uses those messages as the "not runnable" reason.
"""

import math
from datetime import date, datetime, time, timedelta

from . import indicators as I
from .consolidators import TradeBarConsolidator
from .data import TradeBar
from .enums import (AccountType, AlgorithmMode, BrokerageName, DeploymentTarget, InsightDirection, MovingAverageType,
                    OrderStatus, OrderType, Resolution, SecurityType)
from .framework import (InsightManager, NullAlphaModel, NullExecutionModel, NullPortfolioConstructionModel,
                        NullRiskManagementModel, PortfolioTarget, UniverseSettings, call_model)
from .naming import Pascal, hook
from .orders import Order, OrderProperties, Transactions
from .scheduling import Calendar as SchedCalendar, ScheduleManager
from .securities import Portfolio, SecurityManager
from .symbols import Symbol, UnsupportedData, as_symbol, key, personalbb_id

FREE_PORTFOLIO_VALUE_PERCENTAGE = 0.0025


class AlgorithmSettings(Pascal):
    def __init__(self):
        self.free_portfolio_value_percentage = FREE_PORTFOLIO_VALUE_PERCENTAGE
        self.free_portfolio_value = None
        self.automatic_indicator_warm_up = False
        self.liquidate_enabled = True
        self.rebalance_portfolio_on_insight_changes = True
        self.rebalance_portfolio_on_security_changes = True
        self.minimum_order_margin_portfolio_percentage = 0.0
        self.daily_precise_end_time = True
        self.stale_price_time_span = timedelta(hours=1)
        self.warmup_resolution = None
        self.seed_initial_prices = False
        self.max_absolute_portfolio_target_percentage = 1e9
        self.min_absolute_portfolio_target_percentage = 1e-9
        self.trading_days_per_year = 252
        self.databases_refresh_period = timedelta(days=1)


class Chart(Pascal):
    def __init__(self, name, chart_type=None):
        self.name = name
        self.series = {}

    def add_series(self, s):
        self.series[s.name] = s


class Series(Pascal):
    def __init__(self, name, series_type=None, index=0, unit="$", *a, **k):
        if not isinstance(index, int):
            unit, index = index, 0
        self.name, self.series_type, self.index, self.unit = name, series_type, index, unit


class CandlestickSeries(Series):
    pass


class ObjectStore(Pascal):
    """In-memory per run (nothing is written to disk)."""

    def __init__(self):
        self._d = {}

    def save(self, k, v=None):
        self._d[k] = v
        return True

    def save_string(self, k, v):
        return self.save(k, v)

    def save_bytes(self, k, v):
        return self.save(k, v)

    def save_json(self, k, v):
        return self.save(k, v)

    def read(self, k):
        return self._d.get(k)

    read_string = read_bytes = read_json = read

    def contains_key(self, k):
        return k in self._d

    def delete(self, k):
        return self._d.pop(k, None) is not None

    def get_file_path(self, k):
        raise UnsupportedData("object_store.get_file_path: no files in PersonalBB's in-memory object store")

    def keys(self):
        return list(self._d)

    def __iter__(self):
        return iter(self._d.items())

    def __contains__(self, k):
        return k in self._d


class Notify(Pascal):
    def email(self, *a, **k):
        return True

    sms = web = telegram = ftp = sftp = email


class IndicatorHistory(Pascal):
    def __init__(self, rows, name):
        self._rows = list(rows)
        self.current = list(rows)
        from .frame import Frame
        self.data_frame = Frame({"current": [r.value for r in rows]}, [r.time for r in rows])
        self.name = name

    @property
    def count(self):
        return len(self._rows)

    def __len__(self):
        return len(self._rows)

    def __iter__(self):
        return iter(self._rows)

    def __getitem__(self, i):
        if isinstance(i, str):
            return self.current if i == "current" else getattr(self, i)
        return self._rows[i]


class UniverseSchedule(Pascal):
    """universe_settings.schedule.on(date_rule): stored (universe selection here runs at every session)."""

    def __init__(self):
        self.rule = None

    def on(self, rule):
        self.rule = rule


class SubscriptionDataConfig(Pascal):
    def __init__(self, sec, algo):
        self.symbol = sec.symbol
        self.security = sec
        self.resolution = sec.resolution
        self.increment = timedelta(days=1)
        self.data_normalization_mode = sec.data_normalization_mode
        self.consolidators = list(algo._bt.consolidators.get(key(sec.symbol), [])) if algo._bt else []
        self.type = TradeBar
        self.tick_type = 0
        self.fill_data_forward = True
        self.extended_market_hours = False
        self.is_internal_feed = False
        self.price_scale_factor = 1.0


class QCAlgorithm(Pascal):
    """Base class of every algorithm."""

    MAX_TAGS_COUNT = 100
    MAX_NAME_AND_TAGS_CHARACTERS = 200

    def __init__(self):
        if "_bt" in self.__dict__:
            return  # already set up by the engine (a user __init__ calling super().__init__())
        _setup(self, None)

    # ================================================================ hooks (no-ops)
    def initialize(self):
        pass

    def on_data(self, data):
        pass

    def on_order_event(self, order_event):
        pass

    def on_securities_changed(self, changes):
        pass

    def on_end_of_day(self, symbol=None):
        pass

    def on_end_of_algorithm(self):
        pass

    def on_warmup_finished(self):
        pass

    def on_dividends(self, dividends):
        pass

    def on_splits(self, splits):
        pass

    def on_delistings(self, delistings):
        pass

    def on_margin_call(self, requests):
        return requests

    def on_margin_call_warning(self):
        pass

    def on_brokerage_message(self, message):
        pass

    def on_assignment_order_event(self, e):
        pass

    def on_symbol_changed_events(self, e):
        pass

    def on_command(self, data):
        return False

    # ================================================================ time & state
    @property
    def time(self):
        return self._time

    @property
    def utc_time(self):
        return self._time

    @property
    def start_date(self):
        return self._start

    @property
    def end_date(self):
        return self._end

    @property
    def is_warming_up(self):
        return self._warming_up

    @property
    def live_mode(self):
        return False

    @property
    def algorithm_mode(self):
        return AlgorithmMode.BACKTESTING

    @property
    def deployment_target(self):
        return DeploymentTarget.LOCAL_PLATFORM

    @property
    def active_securities(self):
        return self.securities

    @property
    def account_currency(self):
        return self.portfolio.account_currency

    @property
    def date_rules(self):
        return self.schedule.date_rules

    @property
    def time_rules(self):
        return self.schedule.time_rules

    @property
    def benchmark(self):
        return self._benchmark

    @property
    def name(self):
        return self._name

    @name.setter
    def name(self, v):
        self._name = str(v)

    def set_name(self, v):
        self._name = str(v)

    def set_tags(self, *a):
        pass

    def add_tag(self, *a):
        pass

    # ================================================================ configuration
    @staticmethod
    def _as_datetime(a, m=None, d=None):
        if isinstance(a, datetime):
            return a
        if isinstance(a, date):
            return datetime(a.year, a.month, a.day)
        if isinstance(a, str):
            return datetime.fromisoformat(a[:10])
        return datetime(int(a), int(m), int(d))

    def set_start_date(self, year=None, month=None, day=None):
        dt = self._as_datetime(year, month, day)
        if self._locked.get("start"):
            self._requested["start"] = dt
            return
        self._start = dt
        self._time = dt

    def set_end_date(self, year=None, month=None, day=None):
        dt = self._as_datetime(year, month, day)
        if self._locked.get("end"):
            self._requested["end"] = dt
            return
        self._end = dt

    def set_cash(self, *args, **kw):
        if "starting_cash" in kw:
            args = (kw["starting_cash"],)
        if len(args) == 1:
            if self._locked.get("cash"):
                self._requested["cash"] = float(args[0])
                return
            self.portfolio.set_cash(float(args[0]))
        else:
            cur, amount = str(args[0]).upper(), float(args[1])
            if cur == self.portfolio.account_currency:
                if self._locked.get("cash"):
                    self._requested["cash"] = amount
                    return
                self.portfolio.set_cash(amount)
            else:
                self.portfolio.cash_book.add(cur, amount, 0.0)
                self._log("warn", f"set_cash({cur}, {amount:g}): balances in currencies other than the account "
                                  f"currency ({self.portfolio.account_currency}) are not converted by this engine")

    def set_account_currency(self, currency, starting_cash=None):
        self._explicit_currency = str(currency).upper()
        self.portfolio.set_account_currency(currency, None)
        if starting_cash is not None:
            self.set_cash(float(starting_cash))

    def set_benchmark(self, benchmark):
        self._benchmark = benchmark

    def set_brokerage_model(self, model=None, account_type=None):
        if account_type is None and hasattr(model, "owner") and model.owner == "AccountType":
            account_type, model = model, None
        if account_type is not None:
            self._account_type = account_type
        self._brokerage_name = model
        acct = getattr(model, "account_type", None)
        if acct is not None and not hasattr(model, "owner"):
            self._account_type = acct

    def set_brokerage_message_handler(self, handler):
        pass

    def set_time_zone(self, tz):
        self._time_zone = tz

    def set_warm_up(self, period, resolution=None):
        self._warmup = period

    set_warmup = set_warm_up

    def set_security_initializer(self, init):
        self._security_initializer = init

    def set_risk_free_interest_rate_model(self, model):
        pass

    def set_parameters(self, params: dict):
        self._parameters.update({str(k): str(v) for k, v in params.items()})

    def get_parameter(self, name, default_value=None):
        v = self._parameters.get(name)
        if v is None:
            return default_value
        if isinstance(default_value, bool):
            return v.lower() in ("1", "true", "yes", "on")
        if isinstance(default_value, int):
            try:
                return int(float(v))
            except ValueError:
                return default_value
        if isinstance(default_value, float):
            try:
                return float(v)
            except ValueError:
                return default_value
        return v

    def set_runtime_statistic(self, name, value):
        self._runtime_stats[str(name)] = str(value)

    def set_summary_statistic(self, name, value):
        self._summary_stats[str(name)] = str(value)

    def set_statistics_update_period(self, *a):
        pass

    def set_trading_days_per_year(self, n):
        self.settings.trading_days_per_year = n

    def set_algorithm_id(self, *a):
        pass

    def set_live_mode(self, *a):
        pass

    def set_date_time(self, t):
        self._time = t

    def set_option_chain_provider(self, *a):
        raise UnsupportedData("option chains are not supported by PersonalBB's LEAN engine")

    def set_universe_selection(self, model):
        self._universe_models = [model]

    def add_universe_selection(self, model):
        self._universe_models.append(model)

    def set_alpha(self, model):
        self._alphas = [model]

    def add_alpha(self, model):
        self._alphas.append(model)

    def set_portfolio_construction(self, model):
        self._pcm = model

    def set_execution(self, model):
        self._execution = model

    def set_risk_management(self, model):
        self._risk = [model]

    def add_risk_management(self, model):
        self._risk.append(model)

    def add_universe(self, *args, **kw):
        """add_universe(coarse[, fine]) · add_universe(fundamental_selector) · add_universe(self.universe.etf(...)) ·
        add_universe(date_rule, selector). Candidates and data: lean/universes.py."""
        from . import universes as U
        a = list(args)
        if a and isinstance(a[0], U.DynamicUniverse):
            model = a[0]
        elif len(a) >= 2 and hasattr(a[0], "matches") and callable(a[1]):
            model = U.CoarseUniverse(a[1])
            model.date_rule = a[0]
        elif a and isinstance(a[0], type) or (a and isinstance(a[0], str)):
            raise UnsupportedData("custom-data universes (add_universe(DataType, name, selector)) are not supported by "
                                  "PersonalBB's LEAN engine")
        elif a and callable(a[0]):
            fine = a[1] if len(a) > 1 and callable(a[1]) else kw.get("fine_selector")
            model = U.CoarseUniverse(a[0], fine)
        else:
            raise UnsupportedData("add_universe: unsupported arguments")
        self._universe_models.append(model)
        return U.Universe(model)

    def add_universe_options(self, *a, **k):
        raise UnsupportedData("option universes (add_universe_options) are not supported")

    @property
    def universe(self):
        from .universes import UniverseHelper
        return UniverseHelper(self)

    def add_command(self, *a, **k):
        pass

    def link(self, *a, **k):
        return ""

    def train(self, *args):
        f = args[-1]
        if len(args) == 1:
            f()
            return None
        return self.schedule.on(*args)

    def download(self, *a, **k):
        raise UnsupportedData("download(): strategies never fetch from the network in PersonalBB")

    def fundamentals(self, symbols=None, *a, **k):
        """Point-in-time Fundamental(s) as of now (lean/fundamentals.py); a list in, a list out."""
        if isinstance(symbols, (list, tuple)):
            return [self._bt.fundamental_of(s) for s in symbols]
        return self._bt.fundamental_of(symbols)

    def option_chain(self, symbol, flatten=False, *a, **k):
        """The chain of a B3 underlying (or canonical option symbol) on the current session."""
        book = self._bt.option_book()
        u = str(getattr(symbol, "value", symbol)).upper().lstrip("?")
        h = book.handles.get(f"?{u}") or book.add_option(u)
        d = self._bt.day or self._time.date()
        return book.chain_for(h, d) or []

    def future_chain(self, *a, **k):
        raise UnsupportedData("futures are not supported by PersonalBB's LEAN engine")

    @property
    def option_chain_provider(self):
        return _ChainProvider(self)

    # ================================================================ securities
    def _add(self, security_type, ticker, resolution=None, market=None, leverage=None, fill_forward=True, **kw):
        return self._bt.add_security(as_symbol(ticker) if isinstance(ticker, Symbol) else str(ticker), security_type,
                                     resolution, market, leverage)

    def add_equity(self, ticker, resolution=None, market=None, fill_forward=True, leverage=None, extended_market_hours=False,
                   data_normalization_mode=None, *a, **k):
        if isinstance(market, (int, float)) and not isinstance(market, str):  # positional fill_forward/leverage misuse
            market = None
        sec = self._add(SecurityType.EQUITY, ticker, resolution, market, leverage)
        if data_normalization_mode is not None:
            sec.set_data_normalization_mode(data_normalization_mode)
        return sec

    def add_forex(self, ticker, resolution=None, market=None, fill_forward=True, leverage=None, *a, **k):
        return self._add(SecurityType.FOREX, ticker, resolution, market, leverage)

    def add_crypto(self, ticker, resolution=None, market=None, fill_forward=True, leverage=None, *a, **k):
        return self._add(SecurityType.CRYPTO, ticker, resolution, market, leverage)

    def add_index(self, ticker, resolution=None, market=None, fill_forward=True, *a, **k):
        return self._add(SecurityType.INDEX, ticker, resolution, market, None)

    def add_security(self, *args, **kw):
        a = list(args)
        if a and isinstance(a[0], Symbol):
            sym = a.pop(0)
            return self._add(sym.security_type, sym, a[0] if a else kw.get("resolution"), sym.id.market, kw.get("leverage"))
        st = a.pop(0) if a else kw.get("security_type", SecurityType.EQUITY)
        ticker = a.pop(0) if a else kw.get("ticker") or kw.get("symbol")
        res = a.pop(0) if a else kw.get("resolution")
        market = a.pop(0) if a and isinstance(a[0], str) else kw.get("market")
        return self._add(st, ticker, res, market, kw.get("leverage"))

    def _unsupported(self, what):
        def f(*a, **k):
            raise UnsupportedData(f"{what} are not supported by PersonalBB's LEAN engine (daily equity / forex / crypto / "
                                  "index data only)")
        return f

    def add_option(self, underlying, resolution=None, market=None, fill_forward=True, leverage=None, *a, **k):
        """B3 equity options (lean/options_b3.py); US options raise (no free price history)."""
        return self._bt.option_book().add_option(getattr(underlying, "value", underlying), resolution)

    def add_option_contract(self, symbol, resolution=None, *a, **k):
        return self._bt.option_book().ensure_contract_security(symbol)

    def add_future(self, *a, **k):
        self._unsupported("futures")()

    add_index_option = add_index_option_contract = add_future_option = add_future_option_contract = add_future
    add_future_contract = add_crypto_future = add_future

    def add_cfd(self, *a, **k):
        self._unsupported("CFDs")()

    def add_data(self, *a, **k):
        self._unsupported("custom data feeds (add_data)")()

    def add_option_strategy(self, *a, **k):
        self._unsupported("option strategies")()

    def remove_security(self, symbol, tag=""):
        return self._bt.remove_security(symbol)

    def symbol(self, ticker):
        sec = self.securities.get(ticker)
        return sec.symbol if sec is not None else Symbol(ticker)

    def get_last_known_price(self, security):
        sec = security if hasattr(security, "symbol") and hasattr(security, "holdings") else self.securities.get(security)
        return sec.get_last_data() if sec is not None else None

    def get_last_known_prices(self, security):
        b = self.get_last_known_price(security)
        return [b] if b is not None else []

    def is_market_open(self, symbol=None):
        return True

    def _market_of(self, k):
        sec = self.securities.get(k)
        return getattr(sec, "_market", None) if sec is not None else None

    def cusip(self, s):
        return None

    composite_figi = sedol = isin = cusip

    def cik(self, s):
        return None

    # ================================================================ orders
    def _order(self, symbol, quantity, order_type, tag="", properties=None, **kw):
        sec = self.securities.get(symbol)
        if sec is None and self._bt is not None and self._bt._options is not None and key(symbol) in self._bt._options.meta:
            sec = self._bt._options.ensure_contract_security(symbol)
        if sec is None:
            raise KeyError(f"{symbol}: not subscribed (add_equity, add_forex or add_crypto first)")
        o = Order(0, sec.symbol, float(quantity), order_type, self._time, tag, properties, **kw)
        return self._bt.submit(o)

    def market_order(self, symbol, quantity, asynchronous=False, tag="", order_properties=None):
        return self._order(symbol, quantity, OrderType.MARKET, tag, order_properties)

    def limit_order(self, symbol, quantity, limit_price, tag="", order_properties=None):
        return self._order(symbol, quantity, OrderType.LIMIT, tag, order_properties, limit_price=float(limit_price))

    def stop_market_order(self, symbol, quantity, stop_price, tag="", order_properties=None):
        return self._order(symbol, quantity, OrderType.STOP_MARKET, tag, order_properties, stop_price=float(stop_price))

    def stop_limit_order(self, symbol, quantity, stop_price, limit_price, tag="", order_properties=None):
        return self._order(symbol, quantity, OrderType.STOP_LIMIT, tag, order_properties, stop_price=float(stop_price),
                           limit_price=float(limit_price))

    def limit_if_touched_order(self, symbol, quantity, trigger_price, limit_price, tag="", order_properties=None):
        return self._order(symbol, quantity, OrderType.LIMIT_IF_TOUCHED, tag, order_properties,
                           trigger_price=float(trigger_price), limit_price=float(limit_price))

    def trailing_stop_order(self, symbol, quantity, *args, **kw):
        """(trailing_amount, trailing_as_percentage, tag) or (stop_price, trailing_amount, trailing_as_percentage, tag)."""
        a = list(args)
        tag = kw.get("tag", "")
        if len(a) >= 3 and isinstance(a[2], bool):
            stop, amount, pct = float(a[0]), float(a[1]), a[2]
            tag = a[3] if len(a) > 3 else tag
        else:
            amount = float(a[0]) if a else float(kw.get("trailing_amount"))
            pct = a[1] if len(a) > 1 else kw.get("trailing_as_percentage", False)
            tag = a[2] if len(a) > 2 else tag
            stop = None
        return self._order(symbol, quantity, OrderType.TRAILING_STOP, tag, kw.get("order_properties"), stop_price=stop,
                           trailing_amount=amount, trailing_as_percentage=bool(pct))

    def market_on_open_order(self, symbol, quantity, tag="", order_properties=None, asynchronous=False):
        return self._order(symbol, quantity, OrderType.MARKET_ON_OPEN, tag, order_properties)

    def market_on_close_order(self, symbol, quantity, tag="", order_properties=None, asynchronous=False):
        return self._order(symbol, quantity, OrderType.MARKET_ON_CLOSE, tag, order_properties)

    def order(self, symbol, quantity, asynchronous=False, tag="", order_properties=None):
        return self.market_order(symbol, quantity, asynchronous, tag, order_properties)

    def buy(self, symbol, quantity):
        return self.market_order(symbol, abs(quantity))

    def sell(self, symbol, quantity):
        return self.market_order(symbol, -abs(quantity))

    def combo_market_order(self, *a, **k):
        raise UnsupportedData("combo orders (option legs) are not supported by PersonalBB's LEAN engine")

    combo_limit_order = combo_leg_limit_order = combo_market_order

    def exercise_option(self, *a, **k):
        raise UnsupportedData("options are not supported by PersonalBB's LEAN engine")

    def _round_lot(self, sec, q):
        lot = sec.symbol_properties.lot_size or 1.0
        n = math.floor(abs(q) / lot + 1e-9) * lot
        if lot >= 1:
            n = float(int(n))
        return math.copysign(n, q) if n else 0.0

    def _target_quantity(self, symbol, percent):
        """Shares for `percent` of the portfolio (LEAN: of total value less the free buffer), rounded to the lot."""
        sec = self.securities.get(symbol)
        if sec is None or not sec.price:
            return None
        tpv = self.portfolio.total_portfolio_value
        free = self.settings.free_portfolio_value
        free = free if free is not None else tpv * self.settings.free_portfolio_value_percentage
        target_value = percent * (tpv - free)
        mult = sec.symbol_properties.contract_multiplier
        q = target_value / (sec.price * mult)
        # leave room for the fee of the trade (as LEAN does)
        delta = q - sec.holdings.quantity
        if delta:
            fee = self._bt.estimate_fee(sec, delta)
            if fee and abs(delta) * sec.price > fee:
                q -= math.copysign(fee / sec.price, delta)
        return self._round_lot(sec, q) if sec.symbol_properties.lot_size >= 1 else self._round_lot(sec, q)

    def calculate_order_quantity(self, symbol, target):
        q = self._target_quantity(symbol, float(target))
        if q is None:
            return 0.0
        return q - self.securities[symbol].holdings.quantity - self.transactions.get_open_orders_remaining_quantity(symbol)

    def set_holdings(self, symbol_or_targets, percentage=None, liquidate_existing_holdings=False, tag="", order_properties=None):
        if isinstance(symbol_or_targets, (list, tuple)):
            targets = list(symbol_or_targets)
            if isinstance(percentage, bool):
                liquidate_existing_holdings, percentage = percentage, None
            if liquidate_existing_holdings:
                wanted = {key(t.symbol) for t in targets}
                for sec in self.securities.values():
                    if key(sec.symbol) not in wanted and sec.holdings.invested:
                        self.liquidate(sec.symbol, tag)
            # reductions first, so the cash they free can fund the increases
            plan = []
            for t in targets:
                q = self.calculate_order_quantity(t.symbol, t.quantity)
                plan.append((q, t))
            for q, t in sorted(plan, key=lambda p: p[0] * self.securities[p[1].symbol].price):
                if q:
                    self.market_order(t.symbol, q, tag=tag or getattr(t, "tag", ""), order_properties=order_properties)
            return None
        symbol = symbol_or_targets
        if liquidate_existing_holdings:
            for sec in self.securities.values():
                if sec.symbol != symbol and sec.holdings.invested:
                    self.liquidate(sec.symbol, tag)
        q = self.calculate_order_quantity(symbol, float(percentage))
        if q == 0:
            return None
        return self.market_order(symbol, q, tag=tag, order_properties=order_properties)

    def liquidate(self, symbol=None, tag="Liquidated", order_properties=None, asynchronous=False):
        if isinstance(symbol, str) and tag == "Liquidated" and symbol not in self.securities and " " in symbol:
            symbol, tag = None, symbol
        out = []
        secs = [self.securities[symbol]] if symbol is not None else list(self.securities.values())
        for sec in secs:
            self.transactions.cancel_open_orders(sec.symbol)
            q = sec.holdings.quantity
            if q:
                t = self.market_order(sec.symbol, -q, tag=tag, order_properties=order_properties)
                if t is not None:
                    out.append(t)
        return out

    def can_liquidate(self, symbol):
        return True

    def emit_insights(self, *insights):
        flat = []
        for x in insights:
            flat.extend(x if isinstance(x, (list, tuple)) else [x])
        self._bt.register_insights(flat, "Manual")
        self._manual_insights.extend(flat)

    # ================================================================ indicators
    def _feed(self, symbol, ind, resolution=None, selector=None):
        self._bt.register_indicator(symbol, ind, resolution, selector)
        if self.settings.automatic_indicator_warm_up:
            self.warm_up_indicator(symbol, ind, resolution, selector)
        return ind

    def register_indicator(self, symbol, indicator, resolution_or_consolidator=None, selector=None):
        if isinstance(resolution_or_consolidator, TradeBarConsolidator) or hasattr(resolution_or_consolidator, "data_consolidated"):
            cons = resolution_or_consolidator
            cons.data_consolidated += lambda s, bar: I.drive(indicator, selector(bar) if selector else bar)
            if cons not in self._bt.consolidators.get(key(symbol), []):
                self.subscription_manager.add_consolidator(symbol, cons)
            return indicator
        if isinstance(resolution_or_consolidator, timedelta):
            cons = TradeBarConsolidator(resolution_or_consolidator)
            self.subscription_manager.add_consolidator(symbol, cons)
            cons.data_consolidated += lambda s, bar: I.drive(indicator, selector(bar) if selector else bar)
            return indicator
        self._bt.register_indicator(symbol, indicator, resolution_or_consolidator, selector)
        return indicator

    def unregister_indicator(self, indicator):
        self._bt.unregister_indicator(indicator)

    def deregister_indicator(self, indicator):
        self._bt.unregister_indicator(indicator)

    def warm_up_indicator(self, symbol, indicator, resolution=None, selector=None):
        syms = symbol if isinstance(symbol, (list, tuple)) else [symbol]
        n = int(getattr(indicator, "warm_up_period", 0) or getattr(indicator, "period", 0) or 0)
        if n <= 0:
            return
        if isinstance(resolution, timedelta):
            n = int(n * max(1, resolution.days))
        for s in syms:
            for bar in self._bt.bars_before(s, n):
                I.drive(indicator, selector(bar) if selector else bar)

    def indicator_history(self, indicator, symbol, period, resolution=None, selector=None):
        n = period if isinstance(period, int) else None
        bars = self._bt.bars_before(symbol, (n or 252) + int(getattr(indicator, "warm_up_period", 0) or 0))
        rows = []
        ind = indicator
        ind.reset()
        for b in bars:
            I.drive(ind, selector(b) if selector else b)
            if ind.is_ready:
                rows.append(I.IndicatorDataPoint(b.end_time, ind.current.value))
        if n:
            rows = rows[-n:]
        return IndicatorHistory(rows, getattr(ind, "name", "indicator"))

    def create_indicator_name(self, symbol, kind, resolution=None):
        return f"{kind}({key(symbol)}_{str(resolution or 'day').lower()})"

    def resolve_consolidator(self, symbol, resolution, data_type=None):
        return TradeBarConsolidator(resolution)

    def consolidate(self, symbol, period, handler=None, *a, **k):
        if handler is None and a:
            handler = a[-1]
        if not callable(handler):
            for x in (period,) + a:
                if callable(x) and not isinstance(x, (int, timedelta)):
                    handler = x
            period = k.get("period", period)
        cons = TradeBarConsolidator(period)
        if handler is not None:
            cons.data_consolidated += lambda s, bar: handler(bar)
        self.subscription_manager.add_consolidator(symbol, cons)
        return cons

    def _ind(self, symbol, ind, resolution=None, selector=None):
        return self._feed(symbol, ind, resolution, selector)

    def sma(self, symbol, period, resolution=None, selector=None):
        return self._ind(symbol, I.SimpleMovingAverage(self.create_indicator_name(symbol, f"SMA{period}", resolution), period), resolution, selector)

    def ema(self, symbol, period, *args, **kw):
        a = list(args)
        smoothing = None
        resolution = kw.get("resolution")
        if a and isinstance(a[0], float) and not hasattr(a[0], "owner"):
            smoothing = a.pop(0)
        if a:
            resolution = a.pop(0)
        selector = a.pop(0) if a else kw.get("selector")
        smoothing = kw.get("smoothing_factor", smoothing)
        return self._ind(symbol, I.ExponentialMovingAverage(self.create_indicator_name(symbol, f"EMA{period}", resolution),
                                                            period, smoothing), resolution, selector)

    def lwma(self, symbol, period, resolution=None, selector=None):
        return self._ind(symbol, I.LinearWeightedMovingAverage(period), resolution, selector)

    def dema(self, symbol, period, resolution=None, selector=None):
        return self._ind(symbol, I.DoubleExponentialMovingAverage(period), resolution, selector)

    def tema(self, symbol, period, resolution=None, selector=None):
        return self._ind(symbol, I.TripleExponentialMovingAverage(period), resolution, selector)

    def hma(self, symbol, period, resolution=None, selector=None):
        return self._ind(symbol, I.HullMovingAverage(period), resolution, selector)

    def wwma(self, symbol, period, resolution=None, selector=None):
        return self._ind(symbol, I.WilderMovingAverage(period), resolution, selector)

    def rsi(self, symbol, period, moving_average_type=None, resolution=None, selector=None):
        if resolution is None and moving_average_type is not None and getattr(moving_average_type, "owner", "") == "Resolution":
            moving_average_type, resolution = None, moving_average_type
        return self._ind(symbol, I.RelativeStrengthIndex(period, moving_average_type or MovingAverageType.WILDERS), resolution, selector)

    def macd(self, symbol, fast_period=12, slow_period=26, signal_period=9, moving_average_type=None, resolution=None, selector=None):
        if resolution is None and moving_average_type is not None and getattr(moving_average_type, "owner", "") == "Resolution":
            moving_average_type, resolution = None, moving_average_type
        mat = moving_average_type if moving_average_type is not None else MovingAverageType.EXPONENTIAL
        return self._ind(symbol, I.MovingAverageConvergenceDivergence(fast_period, slow_period, signal_period, mat), resolution, selector)

    def bb(self, symbol, period, k=2.0, moving_average_type=None, resolution=None, selector=None):
        if resolution is None and moving_average_type is not None and getattr(moving_average_type, "owner", "") == "Resolution":
            moving_average_type, resolution = None, moving_average_type
        return self._ind(symbol, I.BollingerBands(period, k, moving_average_type if moving_average_type is not None else MovingAverageType.SIMPLE),
                         resolution, selector)

    def atr(self, symbol, period, moving_average_type=None, resolution=None, selector=None):
        if resolution is None and moving_average_type is not None and getattr(moving_average_type, "owner", "") == "Resolution":
            moving_average_type, resolution = None, moving_average_type
        return self._ind(symbol, I.AverageTrueRange(period, moving_average_type), resolution, selector)

    def tr(self, symbol, resolution=None, selector=None):
        return self._ind(symbol, I.TrueRange(), resolution, selector)

    def sto(self, symbol, period=14, k_period=3, d_period=3, resolution=None, selector=None):
        if getattr(k_period, "owner", "") == "Resolution":
            resolution, k_period = k_period, period
            d_period = period
        return self._ind(symbol, I.Stochastic(period, k_period, d_period), resolution, selector)

    def roc(self, symbol, period, resolution=None, selector=None):
        return self._ind(symbol, I.RateOfChange(period), resolution, selector)

    def rocp(self, symbol, period, resolution=None, selector=None):
        return self._ind(symbol, I.RateOfChangePercent(period), resolution, selector)

    def mom(self, symbol, period, resolution=None, selector=None):
        return self._ind(symbol, I.Momentum(period), resolution, selector)

    def momp(self, symbol, period, resolution=None, selector=None):
        return self._ind(symbol, I.MomentumPercent(period), resolution, selector)

    def logr(self, symbol, period, resolution=None, selector=None):
        return self._ind(symbol, I.LogReturn(period), resolution, selector)

    def wilr(self, symbol, period, resolution=None, selector=None):
        return self._ind(symbol, I.WilliamsPercentR(period), resolution, selector)

    def cci(self, symbol, period, moving_average_type=None, resolution=None, selector=None):
        if resolution is None and getattr(moving_average_type, "owner", "") == "Resolution":
            moving_average_type, resolution = None, moving_average_type
        return self._ind(symbol, I.CommodityChannelIndex(period), resolution, selector)

    def adx(self, symbol, period, resolution=None, selector=None):
        return self._ind(symbol, I.AverageDirectionalIndex(period), resolution, selector)

    def std(self, symbol, period, resolution=None, selector=None):
        return self._ind(symbol, I.StandardDeviation(period), resolution, selector)

    def var(self, symbol, period, resolution=None, selector=None):
        return self._ind(symbol, I.Variance(period), resolution, selector)

    def min(self, symbol, period, resolution=None, selector=None):
        return self._ind(symbol, I.Minimum(period), resolution, selector)

    def max(self, symbol, period, resolution=None, selector=None):
        return self._ind(symbol, I.Maximum(period), resolution, selector)

    def mad(self, symbol, period, resolution=None, selector=None):
        return self._ind(symbol, I.MeanAbsoluteDeviation(period), resolution, selector)

    def sum(self, symbol, period, resolution=None, selector=None):
        return self._ind(symbol, I.Sum(period), resolution, selector)

    def aroon(self, symbol, up_period, down_period=None, resolution=None, selector=None):
        if getattr(down_period, "owner", "") == "Resolution":
            down_period, resolution = None, down_period
        return self._ind(symbol, I.AroonOscillator(up_period, down_period or up_period), resolution, selector)

    def dch(self, symbol, upper_period, lower_period=None, resolution=None, selector=None):
        if getattr(lower_period, "owner", "") == "Resolution":
            lower_period, resolution = None, lower_period
        return self._ind(symbol, I.DonchianChannel(upper_period, None, lower_period), resolution, selector)

    def kch(self, symbol, period, k=1.5, moving_average_type=None, resolution=None, selector=None):
        return self._ind(symbol, I.KeltnerChannels(period, k, moving_average_type or MovingAverageType.SIMPLE), resolution, selector)

    def obv(self, symbol, resolution=None, selector=None):
        return self._ind(symbol, I.OnBalanceVolume(), resolution, selector)

    def ad(self, symbol, resolution=None, selector=None):
        return self._ind(symbol, I.AccumulationDistribution(), resolution, selector)

    def vwap(self, symbol, period=None, resolution=None, selector=None):
        if getattr(period, "owner", "") == "Resolution":
            period, resolution = None, period
        return self._ind(symbol, I.VolumeWeightedAveragePriceIndicator(period or 1), resolution, selector)

    def apo(self, symbol, fast_period, slow_period, moving_average_type=None, resolution=None, selector=None):
        return self._ind(symbol, I.AbsolutePriceOscillator(fast_period, slow_period, moving_average_type or MovingAverageType.SIMPLE), resolution, selector)

    def ppo(self, symbol, fast_period, slow_period, moving_average_type=None, resolution=None, selector=None):
        return self._ind(symbol, I.PercentagePriceOscillator(fast_period, slow_period, moving_average_type or MovingAverageType.SIMPLE), resolution, selector)

    def rc(self, symbol, period, k=2.0, resolution=None, selector=None):
        return self._ind(symbol, I.RegressionChannel(period, k), resolution, selector)

    def identity(self, symbol, resolution=None, selector=None, field_name=None):
        return self._ind(symbol, I.Identity(field_name or f"{key(symbol)}"), resolution, selector)

    def filtered_identity(self, symbol, resolution=None, selector=None, filter=None, field_name=None):
        ind = I.Identity(field_name or f"{key(symbol)}")
        if filter is not None:
            def sel(bar, _f=filter, _s=selector):
                return (_s(bar) if _s else bar) if _f(bar) else None
            self._bt.register_indicator(symbol, ind, resolution, sel)
            return ind
        return self._ind(symbol, ind, resolution, selector)

    def delay(self, symbol, period, resolution=None, selector=None):
        return self._ind(symbol, I.Delay(period), resolution, selector)

    def b(self, target, reference, period, resolution=None):
        ind = I.Beta(f"B({key(target)},{key(reference)},{period})", key(target), key(reference), period)
        self._bt.register_indicator(target, ind, resolution, None)
        self._bt.register_indicator(reference, ind, resolution, None)
        return ind

    beta = b

    def c(self, target, reference, period, correlation_type=None, resolution=None):
        ind = I.Correlation(f"C({key(target)},{key(reference)},{period})", key(target), key(reference), period)
        self._bt.register_indicator(target, ind, resolution, None)
        self._bt.register_indicator(reference, ind, resolution, None)
        return ind

    def __getattr__(self, name):
        if name.startswith("__") or name.startswith("_"):
            raise AttributeError(name)
        try:
            return super().__getattr__(name)
        except AttributeError:
            raise AttributeError(f"QCAlgorithm.{name} is not implemented in PersonalBB's LEAN engine") from None

    # ================================================================ history
    @property
    def history(self):
        """self.history(...) and self.history[TradeBar](...) (see engine.Backtest.history)."""
        return _HistoryAccessor(self._bt)

    # ================================================================ charts and logs
    def plot(self, *args):
        a = list(args)
        if len(a) >= 2 and isinstance(a[1], I.IndicatorBase):
            chart = a[0]
            for ind in a[1:]:
                self._bt.plot(chart, getattr(ind, "name", "indicator"), ind.current.value)
            return
        if len(a) == 2:  # plot(series, value): the series gets a chart of its own name
            chart, series, value = a[0], a[0], a[1]
        else:
            chart, series, value = a[0], a[1], a[2]
        if isinstance(value, I.IndicatorBase):
            value = value.current.value
        elif hasattr(value, "close") and not isinstance(value, (int, float)):
            value = value.close
        try:
            v = float(value)
        except (TypeError, ValueError):
            return
        self._bt.plot(str(chart), str(series), v)

    def plot_indicator(self, chart, *indicators):
        flat = [x for x in indicators if isinstance(x, I.IndicatorBase)]
        for ind in flat:
            ind.updated += lambda s, p, _c=chart: self._bt.plot(str(_c), getattr(s, "name", "indicator"), p.value)

    def add_chart(self, chart):
        self._bt.charts.setdefault(getattr(chart, "name", str(chart)), {})

    def record(self, *a):
        self.plot(*a)

    def debug(self, message):
        self._log("debug", message)

    def log(self, message):
        self._log("log", message)

    def error(self, message):
        self._log("error", message)

    def _log(self, level, message):
        self._bt.log(level, str(message))

    def quit(self, message=""):
        if message:
            self._log("log", f"quit: {message}")
        self._bt.quit_requested = True

    def set_quit(self, v=True):
        self._bt.quit_requested = bool(v)

    def _closes_before(self, symbol, n):
        return [b.close for b in self._bt.bars_before(symbol, n)]


class _ChainProvider:
    def __init__(self, algo):
        self._a = algo

    def get_option_contract_list(self, symbol, dt=None):
        ch = self._a.option_chain(symbol)
        return [c.symbol for c in ch]

    GetOptionContractList = get_option_contract_list


class _HistoryAccessor:
    def __init__(self, bt, data_type=None):
        self._bt, self._type = bt, data_type

    def __call__(self, *args, **kw):
        if self._type is not None:
            return self._bt.history(self._type, *args, **kw)
        return self._bt.history(*args, **kw)

    def __getitem__(self, data_type):
        return _HistoryAccessor(self._bt, data_type)


class SubscriptionManager(Pascal):
    def __init__(self, algo):
        self._algo = algo

    def add_consolidator(self, symbol, consolidator, *a):
        self._algo._bt.consolidators.setdefault(key(symbol), []).append(consolidator)

    def remove_consolidator(self, symbol, consolidator):
        lst = self._algo._bt.consolidators.get(key(symbol), [])
        if consolidator in lst:
            lst.remove(consolidator)

    @property
    def subscriptions(self):
        return [SubscriptionDataConfig(s, self._algo) for s in self._algo.securities.values()]

    def subscription_data_config_service(self):
        return self

    def get_subscription_data_configs(self, symbol=None, *a):
        return [c for c in self.subscriptions if symbol is None or c.symbol == symbol]

    @property
    def count(self):
        return len(self._algo.securities)

    def add(self, symbol, resolution=None, *a):
        return self._algo.securities.get(symbol)


def _setup(algo, bt):
    """Engine state on a fresh algorithm instance (before any user __init__)."""
    d = algo.__dict__
    d["_bt"] = bt
    d["_time"] = datetime(2000, 1, 3)
    d["_start"] = None
    d["_end"] = None
    d["_warming_up"] = False
    d["_name"] = type(algo).__name__
    d["_locked"] = {}
    d["_requested"] = {}
    d["_parameters"] = {}
    d["_runtime_stats"] = {}
    d["_summary_stats"] = {}
    d["_benchmark"] = None
    d["_account_type"] = AccountType.MARGIN
    d["_brokerage_name"] = BrokerageName.DEFAULT
    d["_explicit_currency"] = None
    d["_warmup"] = None
    d["_security_initializer"] = None
    d["_time_zone"] = None
    d["_alphas"] = []
    d["_pcm"] = None
    d["_execution"] = None
    d["_risk"] = []
    d["_universe_models"] = []
    d["_manual_insights"] = []
    d["securities"] = SecurityManager()
    d["portfolio"] = Portfolio(d["securities"], "USD")
    d["transactions"] = Transactions(bt) if bt is not None else None
    d["schedule"] = ScheduleManager(algo)
    d["universe_settings"] = UniverseSettings()
    d["settings"] = AlgorithmSettings()
    d["insights"] = InsightManager(algo)
    d["object_store"] = ObjectStore()
    d["notify"] = Notify()
    d["subscription_manager"] = SubscriptionManager(algo)
    d["status"] = None
    d["runtime_statistics"] = d["_runtime_stats"]
    d["brokerage_model"] = None
    d["signal_export"] = Notify()
    d["option_chain_provider_"] = None
    d["universe_manager"] = {}
    d["current_slice"] = None
    d["market_hours_database"] = None
    d["symbol_properties_database"] = None
    d["trade_builder"] = None
    d["insights_generated"] = I.EventHandler()
    d["default_order_properties"] = OrderProperties()
    d["_calendar"] = SchedCalendar([])
    d["universe_settings"].schedule = UniverseSchedule()


# names used by framework models when nothing is set
DEFAULT_MODELS = (NullAlphaModel, NullPortfolioConstructionModel, NullExecutionModel, NullRiskManagementModel)
__all__ = ["QCAlgorithm", "Chart", "Series", "CandlestickSeries", "ObjectStore", "AlgorithmSettings", "PortfolioTarget",
           "InsightDirection", "OrderStatus", "hook", "call_model", "personalbb_id", "Resolution", "time"]
