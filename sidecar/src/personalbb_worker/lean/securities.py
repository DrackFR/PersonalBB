"""Securities, holdings and the portfolio (one account currency; see engine.py for currency handling).

Holdings follow LEAN: average price of the open position, realized profit on reductions (fees kept apart),
holdings_value = quantity × price, unrealized_profit = (price − average) × quantity. Portfolio value = cash +
Σ holdings value (shorts negative). Margin: initial requirement 1/leverage of the absolute holdings value;
margin_remaining = total portfolio value − Σ |holdings value|/leverage.
"""

from .data import TradeBar
from .enums import AccountType, DataNormalizationMode, Resolution, SecurityType
from .naming import Pascal
from .symbols import CallableList, KeyValuePair, SymbolDict, as_symbol


class SymbolProperties(Pascal):
    def __init__(self, lot_size=1.0, minimum_price_variation=0.01, quote_currency="USD", description=""):
        self.lot_size = lot_size
        self.minimum_price_variation = minimum_price_variation
        self.quote_currency = quote_currency
        self.description = description
        self.contract_multiplier = 1.0
        self.minimum_order_size = None
        self.market_ticker = ""


class Exchange(Pascal):
    """Daily engine: the exchange is open on every session that has a bar."""

    def __init__(self, security):
        self._s = security
        self.hours = self
        self.time_zone = "America/New_York"

    @property
    def exchange_open(self):
        return True

    def is_open_during_bar(self, *a, **k):
        return True

    def date_time_is_open(self, *a, **k):
        return True

    def is_date_open(self, *a, **k):
        return True

    def get_next_market_open(self, t, extended=False):
        return t

    def get_next_market_close(self, t, extended=False):
        return t


class SecurityCache(Pascal):
    def __init__(self, security):
        self._s = security
        self.properties = {}

    def get_data(self, data_type=None):
        return self._s._last_bar

    def has_data(self, data_type=None):
        return self._s._last_bar is not None


class Holding(Pascal):
    def __init__(self, security):
        self.security = security
        self.symbol = security.symbol
        self.quantity = 0.0
        self.average_price = 0.0
        self.total_fees = 0.0
        self.profit = 0.0          # realized, before fees
        self.last_trade_profit = 0.0
        self.total_sale_volume = 0.0
        self.total_dividends = 0.0
        self.target = None

    @property
    def price(self):
        return self.security.price

    @property
    def holdings_value(self):
        return self.quantity * self.security.price * self.security.symbol_properties.contract_multiplier

    @property
    def absolute_holdings_value(self):
        return abs(self.holdings_value)

    @property
    def holdings_cost(self):
        return self.quantity * self.average_price

    @property
    def absolute_holdings_cost(self):
        return abs(self.holdings_cost)

    @property
    def unrealized_profit(self):
        return (self.security.price - self.average_price) * self.quantity

    unrealised_profit = unrealized_profit

    @property
    def unrealized_profit_percent(self):
        c = self.absolute_holdings_cost
        return self.unrealized_profit / c if c else 0.0

    @property
    def net_profit(self):
        return self.profit - self.total_fees

    @property
    def invested(self):
        return self.quantity != 0

    hold_stock = invested

    @property
    def is_long(self):
        return self.quantity > 0

    @property
    def is_short(self):
        return self.quantity < 0

    @property
    def absolute_quantity(self):
        return abs(self.quantity)

    @property
    def type(self):
        return self.security.type

    @property
    def total_close_profit(self):
        return self.unrealized_profit

    def apply_fill(self, qty: float, price: float, fee: float) -> float:
        """Update the position for a fill; returns the realized profit of the closed part (before fees)."""
        self.total_fees += fee
        self.total_sale_volume += abs(qty * price)
        q0 = self.quantity
        realized = 0.0
        if q0 == 0 or (q0 > 0) == (qty > 0):
            new = q0 + qty
            self.average_price = (self.average_price * q0 + price * qty) / new if new else 0.0
            self.quantity = new
        else:
            closed = min(abs(qty), abs(q0)) * (1 if q0 > 0 else -1)
            realized = (price - self.average_price) * closed
            new = q0 + qty
            if abs(new) < 1e-12:
                new = 0.0
            if new == 0:
                self.average_price = 0.0
            elif (new > 0) != (q0 > 0):  # flipped: the remainder opens at the fill price
                self.average_price = price
            self.quantity = new
        self.profit += realized
        if realized:
            self.last_trade_profit = realized
        return realized

    def __repr__(self):
        return f"{self.symbol}: {self.quantity:g} @ {self.average_price:.4f}"


SecurityHolding = Holding


class Security(Pascal):
    """A subscribed instrument: last prices, holdings, models and the PersonalBB id that feeds it."""

    def __init__(self, symbol, security_type, resolution, data_id: str, currency: str, leverage: float, lot_size: float):
        self.symbol = as_symbol(symbol)
        self.type = security_type
        self.resolution = resolution
        self.data_id = data_id
        self.quote_currency = currency
        self.symbol_properties = SymbolProperties(lot_size, 0.01, currency)
        self.leverage = leverage
        self.holdings = Holding(self)
        self.exchange = Exchange(self)
        self.cache = SecurityCache(self)
        self.fee_model = None
        self.fill_model = None
        self.slippage_model = None
        self.buying_power_model = None
        self.settlement_model = None
        self.volatility_model = None
        self.price_variation_model = None
        self.margin_model = None
        self.data_normalization_mode = DataNormalizationMode.ADJUSTED
        self.is_tradable = True
        self.is_delisted = False
        self.fill_forward = True
        self.extended_market_hours = False
        self.subscriptions = []
        self._last_bar = None
        self.open = self.high = self.low = self.close = self.price = 0.0
        self.volume = 0.0
        self.local_time = None
        self.properties = {}
        self.data_source = ""

    # ---- prices
    @property
    def has_data(self):
        return self._last_bar is not None

    @property
    def bid_price(self):
        return self.price

    @property
    def ask_price(self):
        return self.price

    @property
    def bid_size(self):
        return 0.0

    @property
    def ask_size(self):
        return 0.0

    @property
    def invested(self):
        return self.holdings.invested

    @property
    def fundamentals(self):
        bt = self.__dict__.get("_bt")
        return bt.fundamental_of(self.symbol) if bt is not None else None

    def set_market_price(self, bar):
        if bar is None:
            return
        if isinstance(bar, TradeBar):
            self._last_bar = bar
            self.open, self.high, self.low, self.close = bar.open, bar.high, bar.low, bar.close
            self.volume = bar.volume
            self.price = bar.close
        else:
            v = float(getattr(bar, "value", bar))
            self.price = self.close = v

    def update_open(self, price: float):
        """Start of a session: only the open is known."""
        self.price = price

    def get_last_data(self):
        return self._last_bar

    # ---- models (stored; the engine reads fee/slippage; others are logged as not modelled)
    def set_fee_model(self, m):
        self.fee_model = m

    def set_fill_model(self, m):
        self.fill_model = m

    def set_slippage_model(self, m):
        self.slippage_model = m

    def set_buying_power_model(self, m):
        self.buying_power_model = m

    set_margin_model = set_buying_power_model

    def set_settlement_model(self, m):
        self.settlement_model = m

    def set_volatility_model(self, m):
        self.volatility_model = m

    def set_leverage(self, lev):
        self.leverage = float(lev)

    def set_data_normalization_mode(self, mode):
        self.data_normalization_mode = mode

    def set_shortable_provider(self, p):
        self.shortable_provider = p

    def set_price_variation_model(self, m):
        self.price_variation_model = m

    def set_margin_interest_rate_model(self, m):
        self.margin_interest_rate_model = m

    def set_option_assignment_model(self, m):
        pass

    def set_buying_power(self, m):
        self.buying_power_model = m

    def add(self, key, value):
        """LEAN dynamic properties: security.add("x", v) then security.x / security.get("x")."""
        self.properties[key] = value
        object.__setattr__(self, key, value)

    def get(self, key, default=None):
        return self.properties.get(key, default)

    def __getitem__(self, k):
        return self.properties[k]

    def __setitem__(self, k, v):
        self.add(k, v)

    def __contains__(self, k):
        return k in self.properties

    def try_get(self, key):
        return key in self.properties, self.properties.get(key)

    def remove(self, key):
        self.properties.pop(key, None)

    def clear(self):
        self.properties.clear()

    def __repr__(self):
        return f"{self.symbol}"


Equity = Security
Forex = Security
Crypto = Security


class SecurityManager(SymbolDict):
    """algorithm.securities: Security objects by symbol (str or Symbol)."""

    def __getattr__(self, name):
        from .naming import snake
        alt = snake(name)
        if alt != name and hasattr(type(self), alt):
            return getattr(self, alt)
        raise AttributeError(name)

    @property
    def total(self):
        return list(self.values())


class CashAmount(Pascal):
    def __init__(self, amount, currency="USD"):
        self.amount, self.currency = float(amount), currency

    def __repr__(self):
        return f"{self.amount:.2f} {self.currency}"


class Cash(Pascal):
    def __init__(self, symbol, amount, conversion_rate=1.0):
        self.symbol, self.amount, self.conversion_rate = symbol, float(amount), conversion_rate
        self.currency_symbol = symbol

    @property
    def value_in_account_currency(self):
        return self.amount * self.conversion_rate


class CashBook(dict):
    def __init__(self, account_currency, securities=None):
        super().__init__()
        self.account_currency = account_currency
        self._sec = securities
        self[account_currency] = Cash(account_currency, 0.0)

    def __missing__(self, cur):
        """A crypto base currency (BTC of BTCUSD): its amount is the position held; price as conversion rate."""
        from .symbols import split_crypto
        cur = str(cur).upper()
        for s in (dict.values(self._sec) if self._sec is not None else []):
            if int(s.type) == int(SecurityType.CRYPTO) and split_crypto(s.symbol.value)[0] == cur:
                return Cash(cur, s.holdings.quantity, s.price)
        raise KeyError(cur)

    @property
    def total_value_in_account_currency(self):
        return sum(c.value_in_account_currency for c in self.values())

    def add(self, symbol, amount, conversion_rate=1.0):
        self[symbol] = Cash(symbol, amount, conversion_rate)
        return self[symbol]


class Portfolio(SymbolDict):
    """algorithm.portfolio: holdings by symbol plus the account aggregates."""

    def __init__(self, securities: SecurityManager, account_currency="USD"):
        super().__init__()
        self._sec = securities
        self.account_currency = account_currency
        self.cash_book = CashBook(account_currency, securities)
        self.unsettled_cash_book = CashBook(account_currency)
        self.margin_call_model = None
        self.positions = None
        self._cash = 0.0

    def __getattr__(self, name):
        from .naming import snake
        alt = snake(name)
        if alt != name and hasattr(type(self), alt):
            return getattr(self, alt)
        raise AttributeError(name)

    def __getitem__(self, k):
        sec = self._sec.get(k)
        if sec is None:
            raise KeyError(f"{k} is not in the portfolio (subscribe it with add_equity, add_forex or add_crypto first)")
        return sec.holdings

    def __contains__(self, k):
        return k in self._sec

    @property
    def keys(self):
        return self._sec.keys

    @property
    def values(self):
        return CallableList(s.holdings for s in dict.values(self._sec))

    def items(self):
        return [(k, s.holdings) for k, s in dict.items(self._sec)]

    def __iter__(self):
        return iter([KeyValuePair(k, s.holdings) for k, s in dict.items(self._sec)])

    def __len__(self):
        return len(self._sec)

    def get(self, k, default=None):
        s = self._sec.get(k)
        return s.holdings if s is not None else default

    # ---- cash
    @property
    def cash(self):
        return self._cash

    @cash.setter
    def cash(self, v):
        self._cash = float(v)
        self.cash_book[self.account_currency].amount = self._cash

    def set_cash(self, *args):
        if len(args) == 1:
            self.cash = float(args[0])
        else:
            cur, amount = args[0], float(args[1])
            if str(cur).upper() == self.account_currency:
                self.cash = amount
            else:
                self.cash_book.add(str(cur).upper(), amount, 0.0)

    def set_account_currency(self, currency, starting_cash=None):
        old = self.account_currency
        self.account_currency = str(currency).upper()
        cash = self.cash_book.pop(old, None)
        self.cash_book.account_currency = self.account_currency
        self.cash_book[self.account_currency] = Cash(self.account_currency, cash.amount if cash else 0.0)
        if starting_cash is not None:
            self.cash = float(starting_cash)

    def _adjust_cash(self, delta: float):
        self.cash = self._cash + delta

    # ---- aggregates
    @property
    def total_holdings_value(self):
        return sum(s.holdings.holdings_value for s in self._sec.values())

    @property
    def total_absolute_holdings_cost(self):
        return sum(s.holdings.absolute_holdings_cost for s in self._sec.values())

    @property
    def total_portfolio_value(self):
        return self._cash + self.total_holdings_value

    @property
    def total_unrealized_profit(self):
        return sum(s.holdings.unrealized_profit for s in self._sec.values())

    total_unrealised_profit = total_unrealized_profit

    @property
    def total_profit(self):
        return sum(s.holdings.profit for s in self._sec.values())

    @property
    def total_net_profit(self):
        return self.total_profit - self.total_fees

    @property
    def total_fees(self):
        return sum(s.holdings.total_fees for s in self._sec.values())

    @property
    def total_sale_volume(self):
        return sum(s.holdings.total_sale_volume for s in self._sec.values())

    @property
    def invested(self):
        return any(s.holdings.invested for s in self._sec.values())

    hold_stock = invested

    @property
    def total_margin_used(self):
        return sum(abs(s.holdings.holdings_value) / max(s.leverage, 1e-9) for s in self._sec.values())

    @property
    def margin_remaining(self):
        return self.total_portfolio_value - self.total_margin_used

    @property
    def maintenance_margin(self):
        return self.total_margin_used

    @property
    def total_portfolio_value_less_free_buffer(self):
        return self.total_portfolio_value

    def get_buying_power(self, symbol, direction=None):
        return self.margin_remaining

    def get_margin_remaining(self, *a):
        return self.margin_remaining

    def summary(self) -> dict:
        return {str(k): {"quantity": s.holdings.quantity, "avg_price": s.holdings.average_price, "price": s.price}
                for k, s in self._sec.items() if s.holdings.invested}


SecurityPortfolioManager = Portfolio


def default_leverage(security_type, account_type) -> float:
    if int(account_type) == AccountType.CASH:
        return 1.0
    st = int(security_type)
    if st in (SecurityType.FOREX, SecurityType.CFD):
        return 50.0
    if st == SecurityType.CRYPTO:
        return 1.0
    return 2.0


def default_lot(security_type) -> float:
    st = int(security_type)
    if st == SecurityType.CRYPTO:
        return 1e-8
    if st == SecurityType.FOREX:
        return 1.0
    return 1.0


DEFAULT_RESOLUTION = Resolution.DAILY
