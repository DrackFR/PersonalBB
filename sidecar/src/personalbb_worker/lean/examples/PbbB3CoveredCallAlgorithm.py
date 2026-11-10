# PersonalBB example strategy (LEAN API, B3 options)
# Category: Options (B3)
# Description: Covered call on PETR4: holds 1,000 shares and sells 10 monthly calls about 5% out of the money, rolled at expiry (B3 chains from brapi Pro, Black-Scholes between snapshots, physical exercise).
from AlgorithmImports import *


class PbbB3CoveredCallAlgorithm(QCAlgorithm):
    def initialize(self):
        self.set_start_date(2024, 1, 2)
        self.set_end_date(2025, 6, 30)
        self.set_cash(100000)
        self.stock = self.add_equity("PETR4", Resolution.DAILY).symbol
        option = self.add_option("PETR4")
        option.set_filter(lambda u: u.calls_only().strikes(0, 6).expiration(10, 45))
        self.option_symbol = option.symbol
        self.call = None

    def on_data(self, data):
        if not self.portfolio[self.stock].invested:
            self.market_order(self.stock, 1000)
            return
        if self.call is not None and self.portfolio[self.call].invested:
            return
        chain = data.option_chains.get(self.option_symbol)
        if not chain:
            return
        spot = self.securities[self.stock].price
        calls = [c for c in chain if c.strike >= c.underlying_last_price * 1.04]
        if not calls:
            return
        expiry = min(c.expiry for c in calls)
        c = min((x for x in calls if x.expiry == expiry), key=lambda x: abs(x.strike - x.underlying_last_price * 1.05))
        self.call = c.symbol
        self.market_order(c.symbol, -10)
        self.debug(f"sold {c.symbol} K={c.strike:.2f} exp={c.expiry:%Y-%m-%d} px={c.last_price:.2f} "
                   f"iv={c.implied_volatility:.2f} delta={c.greeks.delta:.2f} ({c.mark_source}); spot(adj)={spot:.2f}")
