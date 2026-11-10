"""Orders, tickets, order events, fee models and the transaction manager.

Fee models (account currency; `fees=auto` picks one per data market, `fees=zero` none):
  US equities / ETFs / Yahoo listings  Interactive Brokers fixed: US$ 0.005 per share, min US$ 1, max 1 % of the value
  B3                                   emolumentos + liquidação 0.03 % of the value, zero brokerage
  crypto                               0.10 % of the value (exchange taker fee)
  forex                                0.002 % of the value (0.2 bp), min 2 units of the account currency
A strategy's own set_fee_model / security initializer wins (ConstantFeeModel, FeeModel subclasses with
get_order_fee(parameters) returning OrderFee(CashAmount(...))).
"""

from .enums import OrderDirection, OrderStatus, OrderType, TimeInForce
from .naming import Pascal
from .securities import CashAmount
from .symbols import as_symbol


class OrderProperties(Pascal):
    def __init__(self, *a, **k):
        self.time_in_force = TimeInForce.GOOD_TIL_CANCELED
        for kk, v in k.items():
            setattr(self, kk, v)


InteractiveBrokersOrderProperties = OrderProperties
IndiaOrderProperties = OrderProperties
GDAXOrderProperties = OrderProperties
CoinbaseOrderProperties = OrderProperties
BinanceOrderProperties = OrderProperties
KrakenOrderProperties = OrderProperties
BitfinexOrderProperties = OrderProperties
BybitOrderProperties = OrderProperties
TradeStationOrderProperties = OrderProperties
AlpacaOrderProperties = OrderProperties


class Order(Pascal):
    def __init__(self, oid, symbol, quantity, order_type, time, tag="", properties=None, **kw):
        self.id = oid
        self.symbol = as_symbol(symbol)
        self.quantity = float(quantity)
        self.type = order_type
        self.status = OrderStatus.NEW
        self.time = time
        self.created_time = time
        self.last_fill_time = None
        self.last_update_time = None
        self.canceled_time = None
        self.tag = tag or ""
        self.properties = properties or OrderProperties()
        self.limit_price = kw.get("limit_price")
        self.stop_price = kw.get("stop_price")
        self.trigger_price = kw.get("trigger_price")
        self.trailing_amount = kw.get("trailing_amount")
        self.trailing_as_percentage = kw.get("trailing_as_percentage", False)
        self.stop_triggered = False
        self.trigger_touched = False
        self.price = 0.0
        self.price_currency = ""
        self.broker_id = []
        self.contingent_id = 0
        self.group_order_manager = None

    @property
    def direction(self):
        return OrderDirection.BUY if self.quantity > 0 else OrderDirection.SELL if self.quantity < 0 else OrderDirection.HOLD

    @property
    def absolute_quantity(self):
        return abs(self.quantity)

    @property
    def time_in_force(self):
        return getattr(self.properties, "time_in_force", TimeInForce.GOOD_TIL_CANCELED)

    @property
    def value(self):
        return self.quantity * self.price

    def get_value(self, security=None):
        return self.quantity * (security.price if security is not None else self.price)

    def __repr__(self):
        return f"OrderId: {self.id} {self.symbol} {self.quantity:g} {self.type} {self.status}"


class OrderEvent(Pascal):
    def __init__(self, order_id=0, symbol=None, utc_time=None, status=OrderStatus.NONE, direction=None, fill_price=0.0,
                 fill_quantity=0.0, order_fee=None, message=""):
        self.order_id = order_id
        self.id = order_id
        self.symbol = as_symbol(symbol) if symbol is not None else None
        self.utc_time = utc_time
        self.status = status
        self.direction = direction
        self.fill_price = float(fill_price)
        self.fill_price_currency = ""
        self.fill_quantity = float(fill_quantity)
        self.order_fee = order_fee or OrderFee(CashAmount(0.0))
        self.message = message
        self.is_assignment = False
        self.is_in_the_money = False
        self.quantity = 0.0
        self.limit_price = None
        self.stop_price = None
        self.ticket = None

    @property
    def absolute_fill_quantity(self):
        return abs(self.fill_quantity)

    def to_string(self):
        return repr(self)

    def __repr__(self):
        return (f"Time: {self.utc_time} OrderID: {self.order_id} Symbol: {self.symbol} Status: {self.status} "
                f"Quantity: {self.fill_quantity:g} FillPrice: {self.fill_price:.4f}")


class UpdateOrderFields(Pascal):
    def __init__(self, quantity=None, limit_price=None, stop_price=None, trigger_price=None, trailing_amount=None, tag=None):
        self.quantity, self.limit_price, self.stop_price = quantity, limit_price, stop_price
        self.trigger_price, self.trailing_amount, self.tag = trigger_price, trailing_amount, tag


class OrderResponse(Pascal):
    def __init__(self, ok=True, message=""):
        self.is_success = ok
        self.is_error = not ok
        self.error_message = message
        self.error_code = 0 if ok else -1


class OrderField:
    LIMIT_PRICE = "limit_price"
    STOP_PRICE = "stop_price"
    TRIGGER_PRICE = "trigger_price"
    TRAILING_AMOUNT = "trailing_amount"
    TRAILING_AS_PERCENTAGE = "trailing_as_percentage"
    LimitPrice, StopPrice, TriggerPrice, TrailingAmount = LIMIT_PRICE, STOP_PRICE, TRIGGER_PRICE, TRAILING_AMOUNT


class OrderTicket(Pascal):
    def __init__(self, order: Order, broker):
        self._order = order
        self._broker = broker
        self.order_events = []
        self.quantity_filled = 0.0
        self.average_fill_price = 0.0
        self.order_closed = False
        self.submit_request = self
        self.cancel_request = None
        self.update_requests = []

    @property
    def order_id(self):
        return self._order.id

    @property
    def symbol(self):
        return self._order.symbol

    @property
    def quantity(self):
        return self._order.quantity

    @property
    def status(self):
        return self._order.status

    @property
    def order_type(self):
        return self._order.type

    @property
    def tag(self):
        return self._order.tag

    @property
    def time(self):
        return self._order.time

    @property
    def response(self):
        return OrderResponse(self._order.status != OrderStatus.INVALID)

    @property
    def is_success(self):
        return self._order.status != OrderStatus.INVALID

    def get(self, field):
        f = getattr(field, "value", field)
        return getattr(self._order, str(f), None)

    def get_most_recent_order_response(self):
        return self.response

    def cancel(self, tag=""):
        return self._broker.cancel(self._order.id, tag)

    def update(self, fields: UpdateOrderFields):
        return self._broker.update(self._order.id, fields)

    def update_quantity(self, quantity, tag=None):
        return self.update(UpdateOrderFields(quantity=quantity, tag=tag))

    def update_limit_price(self, price, tag=None):
        return self.update(UpdateOrderFields(limit_price=price, tag=tag))

    def update_stop_price(self, price, tag=None):
        return self.update(UpdateOrderFields(stop_price=price, tag=tag))

    def update_trigger_price(self, price, tag=None):
        return self.update(UpdateOrderFields(trigger_price=price, tag=tag))

    def update_tag(self, tag):
        return self.update(UpdateOrderFields(tag=tag))

    def __repr__(self):
        return f"OrderTicket {self.order_id}: {self.symbol} {self.quantity:g} {self.status}"

    def to_string(self):
        return repr(self)


# ---------------------------------------------------------------- fees

class OrderFee(Pascal):
    def __init__(self, value=None):
        self.value = value if isinstance(value, CashAmount) else CashAmount(float(value or 0.0))

    def __repr__(self):
        return repr(self.value)


OrderFee.ZERO = OrderFee(CashAmount(0.0))
OrderFee.Zero = OrderFee.ZERO


class OrderFeeParameters(Pascal):
    def __init__(self, security, order):
        self.security, self.order = security, order


class FeeModel(Pascal):
    """Zero fees (LEAN's FeeModel base)."""

    def get_order_fee(self, parameters):
        return OrderFee(CashAmount(0.0, getattr(parameters.security, "quote_currency", "USD")))


class ConstantFeeModel(FeeModel):
    def __init__(self, fee=0.0, currency="USD"):
        self.fee, self.currency = float(fee), currency

    def get_order_fee(self, parameters):
        return OrderFee(CashAmount(self.fee, self.currency))


class InteractiveBrokersFeeModel(FeeModel):
    """US$ 0.005 per share, minimum US$ 1, at most 1 % of the order value."""

    def __init__(self, *a, **k):
        pass

    def get_order_fee(self, parameters):
        o, s = parameters.order, parameters.security
        qty = abs(o.quantity)
        value = qty * s.price
        fee = max(1.0, 0.005 * qty)
        fee = min(fee, 0.01 * value) if value > 0 else fee
        return OrderFee(CashAmount(fee, "USD"))


class B3FeeModel(FeeModel):
    """Emolumentos (0.005 %) + liquidação (0.025 %) on the traded value; zero brokerage."""
    RATE = 0.0003

    def get_order_fee(self, parameters):
        return OrderFee(CashAmount(abs(parameters.order.quantity) * parameters.security.price * self.RATE, "BRL"))


class PercentFeeModel(FeeModel):
    def __init__(self, rate=0.001, minimum=0.0):
        self.rate, self.minimum = rate, minimum

    def get_order_fee(self, parameters):
        v = abs(parameters.order.quantity) * parameters.security.price
        return OrderFee(CashAmount(max(self.minimum, v * self.rate), parameters.security.quote_currency))


def CryptoFeeModel():
    return PercentFeeModel(0.001)


def ForexFeeModel():
    return PercentFeeModel(0.00002, 2.0)


# LEAN brokerage fee model names -> closest model here
GDAXFeeModel = CoinbaseFeeModel = BinanceFeeModel = BitfinexFeeModel = KrakenFeeModel = BybitFeeModel = \
    lambda *a, **k: PercentFeeModel(0.001)
AlpacaFeeModel = TradierFeeModel = ZerodhaFeeModel = SamcoFeeModel = AxosFeeModel = lambda *a, **k: FeeModel()
FxcmFeeModel = OandaFeeModel = lambda *a, **k: ForexFeeModel()
AlphaStreamsFeeModel = lambda *a, **k: FeeModel()


def auto_fee_model(market: str):
    return {"US": InteractiveBrokersFeeModel(), "YF": InteractiveBrokersFeeModel(), "B3": B3FeeModel(),
            "CRYPTO": CryptoFeeModel(), "FX": ForexFeeModel()}.get(market, InteractiveBrokersFeeModel())


# ---------------------------------------------------------------- slippage / fills (models stored; see engine)

class ConstantSlippageModel(Pascal):
    def __init__(self, slippage_percent=0.0, *a):
        self.slippage_percent = float(slippage_percent)

    def get_slippage_approximation(self, asset, order):
        return asset.price * self.slippage_percent


class NullSlippageModel(ConstantSlippageModel):
    def __init__(self, *a):
        super().__init__(0.0)


class VolumeShareSlippageModel(ConstantSlippageModel):
    def __init__(self, volume_limit=0.025, price_impact=0.1):
        super().__init__(0.0)
        self.volume_limit, self.price_impact = volume_limit, price_impact

    def get_slippage_approximation(self, asset, order):
        vol = getattr(asset, "volume", 0.0) or 0.0
        if vol <= 0:
            return 0.0
        share = min(abs(order.quantity) / vol, self.volume_limit)
        return asset.price * self.price_impact * share * share


MarketImpactSlippageModel = VolumeShareSlippageModel


class FillModel(Pascal):
    """Placeholder for LEAN fill models: the engine's own fill rules apply (see engine.py); a strategy that relies
    on a custom fill model gets a warning in the logs."""

    def __init__(self, *a, **k):
        pass


ImmediateFillModel = EquityFillModel = LatestPriceFillModel = FutureFillModel = FillModel


class Fill(Pascal):
    def __init__(self, *events):
        self.events = list(events)


class BuyingPowerModel(Pascal):
    def __init__(self, *a, **k):
        pass


SecurityMarginModel = CashBuyingPowerModel = PatternDayTradingMarginModel = ConstantBuyingPowerModel = BuyingPowerModel
NullBuyingPowerModel = BuyingPowerModel


class SettlementModel(Pascal):
    def __init__(self, *a, **k):
        pass


ImmediateSettlementModel = DelayedSettlementModel = AccountCurrencyImmediateSettlementModel = SettlementModel


class Transactions(Pascal):
    """algorithm.transactions: orders and tickets."""

    def __init__(self, broker):
        self._b = broker

    @property
    def orders_count(self):
        return len(self._b.orders)

    def get_order_by_id(self, oid):
        return self._b.orders.get(int(oid))

    def get_order_ticket(self, oid):
        return self._b.tickets.get(int(oid))

    def get_orders(self, filt=None):
        out = list(self._b.orders.values())
        return [o for o in out if filt(o)] if callable(filt) else out

    def get_order_tickets(self, filt=None):
        out = list(self._b.tickets.values())
        return [t for t in out if filt(t)] if callable(filt) else out

    def get_open_orders(self, symbol=None, filt=None):
        out = [o for o in self._b.orders.values() if o.status in (OrderStatus.NEW, OrderStatus.SUBMITTED,
                                                                   OrderStatus.PARTIALLY_FILLED, OrderStatus.UPDATE_SUBMITTED)]
        if symbol is not None and not callable(symbol):
            out = [o for o in out if o.symbol == symbol]
        elif callable(symbol):
            out = [o for o in out if symbol(o)]
        return out

    def get_open_order_tickets(self, symbol=None):
        ids = {o.id for o in self.get_open_orders(symbol)}
        return [t for i, t in self._b.tickets.items() if i in ids]

    def get_open_orders_remaining_quantity(self, symbol=None):
        return sum(o.quantity - self._b.tickets[o.id].quantity_filled for o in self.get_open_orders(symbol))

    def cancel_open_orders(self, symbol=None, tag=""):
        return [self._b.cancel(o.id, tag) for o in self.get_open_orders(symbol)]

    def cancel_order(self, oid, tag=""):
        return self._b.cancel(int(oid), tag)

    def update_order(self, request):
        return self._b.update(request.order_id, request)

    @property
    def last_order_id(self):
        return max(self._b.orders, default=0)

    def get_order_events(self, oid):
        t = self._b.tickets.get(int(oid))
        return t.order_events if t else []

    def wait_for_order(self, oid):
        return True

