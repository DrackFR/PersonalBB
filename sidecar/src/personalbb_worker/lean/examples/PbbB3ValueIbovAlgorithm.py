# PersonalBB example strategy (LEAN API, B3 fundamentals)
# Category: Fundamental (B3)
# Description: Value on the Ibovespa: every month buys the 8 index members with the lowest price-to-book among those with positive TTM earnings and ROE above 10% (CVM DFP/ITR point in time), equal weight.
from AlgorithmImports import *


class PbbB3ValueIbovAlgorithm(QCAlgorithm):
    def initialize(self):
        self.set_start_date(2024, 1, 2)
        self.set_end_date(2025, 6, 30)
        self.set_cash(100000)
        self.universe_settings.resolution = Resolution.DAILY
        self.universe_settings.pool = "IBOV"          # PersonalBB: the candidate pool (MEMB members of today)
        self.add_universe(self.select)
        self.month = -1

    def select(self, fundamental):
        if self.time.month == self.month:
            return Universe.UNCHANGED
        self.month = self.time.month
        ok = [f for f in fundamental if f.has_fundamental_data and f.valuation_ratios.pe_ratio > 0
              and f.operation_ratios.roe.one_year > 0.10 and f.valuation_ratios.pb_ratio > 0]
        return [f.symbol for f in sorted(ok, key=lambda f: f.valuation_ratios.pb_ratio)[:8]]

    def on_securities_changed(self, changes):
        for s in changes.removed_securities:
            if s.invested:
                self.liquidate(s.symbol)
        n = len([s for s in self.active_securities.values if s.is_tradable])
        for s in changes.added_securities:
            self.set_holdings(s.symbol, 0.95 / max(8, n))
