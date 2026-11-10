# PersonalBB example strategy (LEAN API, SEC fundamentals)
# Category: Fundamental (US)
# Description: Magic-formula style ranking on the US100 pool: every month ranks earnings yield (EBIT / EV) and return on assets (SEC companyfacts, point in time) and holds the 10 best combined ranks, equal weight.
from AlgorithmImports import *


class PbbUS100MagicFormulaAlgorithm(QCAlgorithm):
    def initialize(self):
        self.set_start_date(2024, 1, 2)
        self.set_end_date(2025, 6, 30)
        self.set_cash(100000)
        self.universe_settings.resolution = Resolution.DAILY
        self.add_universe(self.coarse, self.fine)
        self.month = -1

    def coarse(self, coarse):
        if self.time.month == self.month:
            return Universe.UNCHANGED
        return [c.symbol for c in coarse if c.has_fundamental_data and c.price > 5]

    def fine(self, fine):
        self.month = self.time.month
        rows = [f for f in fine if f.asset_classification.morningstar_sector_code not in (103, 207)
                and f.valuation_ratios.ev_to_ebit > 0 and f.operation_ratios.roa.one_year == f.operation_ratios.roa.one_year]
        by_ey = sorted(rows, key=lambda f: f.valuation_ratios.ev_to_ebit)
        by_roa = sorted(rows, key=lambda f: -f.operation_ratios.roa.one_year)
        score = {f.symbol: by_ey.index(f) + by_roa.index(f) for f in rows}
        return sorted(score, key=score.get)[:10]

    def on_securities_changed(self, changes):
        for s in changes.removed_securities:
            if s.invested:
                self.liquidate(s.symbol)
        for s in changes.added_securities:
            self.set_holdings(s.symbol, 0.095)
