"""ALGO / lean engine (offline, synthetic bars): symbol mapping, the snake/Pascal API bridge, indicators against
reference values, order fills and fees, set_holdings arithmetic, scheduling, history, warm-up, the framework
pipeline, symbol substitution and the result shape."""

from _isolation import TMP as _TMP  # noqa: F401  (throwaway state dir before importing the worker)

import math
import random
import unittest
from datetime import date, timedelta

from personalbb_worker.lean import feed, indicators as I, runner
from personalbb_worker.lean.enums import Resolution, SecurityType, Market
from personalbb_worker.lean.naming import snake
from personalbb_worker.lean.symbols import Symbol, UnsupportedData, personalbb_id


def bars(n=300, seed=1, p=100.0, d0=date(2021, 1, 4), drift=0.0004, sd=0.012):
    r = random.Random(seed)
    out, d = [], d0
    while len(out) < n:
        if d.weekday() < 5:
            o = p * math.exp(r.gauss(0, 0.003))
            p = o * math.exp(r.gauss(drift, sd))
            out.append((d.isoformat(), o, max(o, p) * 1.004, min(o, p) * 0.996, p, 1e6))
        d += timedelta(days=1)
    return out


def flat(prices, d0=date(2021, 1, 4)):
    """Bars with given (open, close) pairs; high/low = max/min ± 1."""
    out, d, i = [], d0, 0
    while i < len(prices):
        if d.weekday() < 5:
            o, c = prices[i]
            out.append((d.isoformat(), o, max(o, c) + 1, min(o, c) - 1, c, 1e6))
            i += 1
        d += timedelta(days=1)
    return out


HEAD = "from AlgorithmImports import *\n"


def run(src, data, params=None, **kw):
    prov = feed.StaticProvider(data, kw.pop("currency", None))
    return runner.run(HEAD + src, params or {}, prov, "<test>", [], capture_stdout=False, **kw)


class SymbolTest(unittest.TestCase):
    def test_mapping(self):
        self.assertEqual(personalbb_id("SPY"), "SPY.US")
        self.assertEqual(personalbb_id("BRK.B"), "BRK-B.US")
        self.assertEqual(personalbb_id("PETR4"), "PETR4")
        self.assertEqual(personalbb_id("BOVA11", SecurityType.EQUITY, Market.USA), "BOVA11")  # B3 shape wins
        self.assertEqual(personalbb_id("VALE", SecurityType.EQUITY, Market.BRAZIL), "VALE")
        self.assertEqual(personalbb_id("SAP.DE"), "SAP.DE.YF")
        self.assertEqual(personalbb_id("RELIANCE", SecurityType.EQUITY, Market.INDIA), "RELIANCE.NS.YF")
        self.assertEqual(personalbb_id("EURUSD", SecurityType.FOREX), "EURUSD_X.YF")
        self.assertEqual(personalbb_id("BTCUSD", SecurityType.CRYPTO), "BTC-USD.CRYPTO")
        self.assertEqual(personalbb_id("ETHUSDT", SecurityType.CRYPTO), "ETH-USD.CRYPTO")
        self.assertEqual(personalbb_id("BTCBRL", SecurityType.CRYPTO), "BTC-BRL.CRYPTO")
        self.assertEqual(personalbb_id("SPX", SecurityType.INDEX), "IDX_GSPC.YF")
        self.assertEqual(personalbb_id("IBOV", SecurityType.INDEX), "IBOV.IDX")
        self.assertEqual(personalbb_id("AAPL.US"), "AAPL.US")
        for st in (SecurityType.OPTION, SecurityType.FUTURE, SecurityType.CFD):
            with self.assertRaises(UnsupportedData):
                personalbb_id("ES", st)

    def test_symbol_equals_its_ticker(self):
        s = Symbol.create("spy", SecurityType.EQUITY, Market.USA)
        self.assertEqual(s, "SPY")
        self.assertEqual(hash(s), hash("SPY"))
        self.assertEqual({s: 1}["SPY"], 1)
        self.assertEqual(str(s), "SPY")


class NamingTest(unittest.TestCase):
    def test_snake(self):
        for a, b in [("SetHoldings", "set_holdings"), ("IsReady", "is_ready"), ("SMA", "sma"), ("OnEndOfDay", "on_end_of_day"),
                     ("MarginRemaining", "margin_remaining"), ("BB", "bb"), ("TotalPortfolioValue", "total_portfolio_value")]:
            self.assertEqual(snake(a), b)
        self.assertEqual(Resolution.Daily, Resolution.DAILY)
        self.assertEqual(str(Resolution.DAILY), "Daily")


class IndicatorTest(unittest.TestCase):
    xs = [44.34, 44.09, 44.15, 43.61, 44.33, 44.83, 45.10, 45.42, 45.84, 46.08, 45.89, 46.03, 45.61, 46.28, 46.28, 46.00,
          46.03, 46.41, 46.22, 45.64, 46.21]

    def feed(self, ind, xs=None):
        for i, x in enumerate(xs or self.xs):
            ind.update(i, x)
        return ind

    def test_sma_ema(self):
        s = self.feed(I.SimpleMovingAverage(5))
        self.assertAlmostEqual(s.current.value, sum(self.xs[-5:]) / 5)
        self.assertTrue(s.is_ready)
        e = I.ExponentialMovingAverage(5)
        e.update(0, 10.0)
        self.assertEqual(e.current.value, 10.0)  # identity seed
        self.assertFalse(e.is_ready)
        e.update(1, 16.0)
        self.assertAlmostEqual(e.current.value, 16 * (2 / 6) + 10 * (4 / 6))

    def test_rsi_wilders(self):
        r = self.feed(I.RelativeStrengthIndex(14))
        # reference: Wilder averages seeded with the SMA of the first 14 changes
        ch = [b - a for a, b in zip(self.xs, self.xs[1:])]
        g = sum(max(c, 0) for c in ch[:14]) / 14
        lo = sum(max(-c, 0) for c in ch[:14]) / 14
        for c in ch[14:]:
            g = (g * 13 + max(c, 0)) / 14
            lo = (lo * 13 + max(-c, 0)) / 14
        self.assertTrue(r.is_ready)
        self.assertAlmostEqual(r.current.value, 100 - 100 / (1 + g / lo), places=9)
        self.assertEqual(I.RelativeStrengthIndex(14).warm_up_period, 15)

    def test_bollinger_population_std(self):
        b = self.feed(I.BollingerBands(20, 2))
        w = self.xs[-20:]
        m = sum(w) / 20
        sd = math.sqrt(sum((x - m) ** 2 for x in w) / 20)
        self.assertAlmostEqual(b.middle_band.current.value, m)
        self.assertAlmostEqual(b.upper_band.current.value, m + 2 * sd)
        self.assertAlmostEqual(b.lower_band.current.value, m - 2 * sd)

    def test_macd_roc_momentum(self):
        m = self.feed(I.MovingAverageConvergenceDivergence(3, 6, 4))
        f, s = I.ExponentialMovingAverage(3), I.ExponentialMovingAverage(6)
        for i, x in enumerate(self.xs):
            f.update(i, x)
            s.update(i, x)
        self.assertAlmostEqual(m.current.value, f.current.value - s.current.value)
        self.assertAlmostEqual(m.histogram.current.value, m.current.value - m.signal.current.value)
        roc = self.feed(I.RateOfChange(3))
        self.assertAlmostEqual(roc.current.value, self.xs[-1] / self.xs[-4] - 1)
        mom = self.feed(I.Momentum(3))
        self.assertAlmostEqual(mom.current.value, self.xs[-1] - self.xs[-4])

    def test_atr_and_stochastic_on_bars(self):
        from personalbb_worker.lean.data import TradeBar
        bs = [TradeBar(None, "X", o, h, lo, c, 1) for _, o, h, lo, c, _ in flat([(10, 11), (11, 12), (12, 10), (10, 13), (13, 13)])]
        atr = I.AverageTrueRange(3)
        sto = I.Stochastic(3, 1, 1)
        trs, pc = [], None
        for b in bs:
            atr.update(b)
            sto.update(b)
            trs.append(b.high - b.low if pc is None else max(b.high - b.low, abs(b.high - pc), abs(b.low - pc)))
            pc = b.close
        w = sum(trs[:3]) / 3
        for tr in trs[3:]:
            w = (w * 2 + tr) / 3
        self.assertAlmostEqual(atr.current.value, w)
        hi, lo = max(b.high for b in bs[-3:]), min(b.low for b in bs[-3:])
        self.assertAlmostEqual(sto.fast_stoch.current.value, 100 * (bs[-1].close - lo) / (hi - lo))

    def test_composite_and_of(self):
        a, b = I.Identity("a"), I.Identity("b")
        diff = I.IndicatorExtensions.minus(a, b)
        a.update(0, 5.0)
        b.update(0, 2.0)
        self.assertEqual(diff.current.value, 3.0)
        rsi = I.RelativeStrengthIndex(2)
        sma_of = I.IndicatorExtensions.sma(rsi, 2)
        for i, x in enumerate([1, 2, 3, 2, 4]):
            rsi.update(i, x)
        self.assertTrue(sma_of.samples > 0)


class OrderAndFillTest(unittest.TestCase):
    BH = """
class A(QCAlgorithm):
    def initialize(self):
        self.set_start_date(2021, 1, 4)
        self.set_end_date(2021, 3, 1)
        self.set_cash(100000)
        self.add_equity("SPY", Resolution.DAILY)
    def on_data(self, data):
        if not self.portfolio.invested:
            self.set_holdings("SPY", 1.0)
"""

    def test_next_open_fill_and_ib_fee(self):
        data = {"SPY.US": flat([(100, 100), (101, 102), (103, 104)] + [(104, 104)] * 30)}
        res = run(self.BH, data)
        self.assertEqual(res["status"], "completed", res.get("error"))
        o = res["orders"][0]
        self.assertEqual(o["price"], 101.0)  # decided at the close of day 1, filled at day 2's open
        self.assertTrue(o["fill_time"].startswith("2021-01-05"))
        # set_holdings: (TPV − 0.25 % buffer − fee) / price at the decision close, whole shares
        self.assertEqual(o["quantity"], math.floor((100000 * 0.9975 - 0.005 * 997) / 100))
        self.assertAlmostEqual(o["fee"], max(1.0, 0.005 * o["quantity"]))
        self.assertAlmostEqual(res["equity"][0], 100000.0)  # day 1 still flat
        self.assertAlmostEqual(res["equity"][1], 100000 - o["quantity"] * 101 - o["fee"] + o["quantity"] * 102, places=6)

    def test_same_bar_close_fill(self):
        data = {"SPY.US": flat([(100, 100), (101, 102)] + [(104, 104)] * 20)}
        res = run(self.BH, data, {"fill": "close"})
        self.assertEqual(res["orders"][0]["price"], 100.0)
        self.assertTrue(res["orders"][0]["fill_time"].startswith("2021-01-04"))

    def test_b3_fees_and_zero_fees(self):
        src = self.BH.replace('"SPY"', '"PETR4"')
        data = {"PETR4": flat([(30, 30), (30, 31)] + [(31, 31)] * 20)}
        res = run(src, data)
        o = res["orders"][0]
        self.assertAlmostEqual(o["fee"], o["quantity"] * 30 * 0.0003)
        self.assertEqual(res["currency"], "BRL")
        res0 = run(src, data, {"fees": "zero"})
        self.assertEqual(res0["orders"][0]["fee"], 0.0)

    def test_limit_and_stop_orders(self):
        src = """
class A(QCAlgorithm):
    def initialize(self):
        self.set_start_date(2021, 1, 4)
        self.set_end_date(2021, 2, 1)
        self.add_equity("SPY")
        self.done = False
    def on_data(self, data):
        if not self.done:
            self.done = True
            self.limit_order("SPY", 10, 95)        # rests; day 3 gaps down to an open of 94 -> filled at 94
            self.stop_market_order("SPY", 5, 120)   # buy stop: day 4 opens at 121, above the stop
"""
        data = {"SPY.US": flat([(100, 100), (99, 98), (94, 96), (121, 124)] + [(124, 124)] * 15)}
        res = run(src, data)
        fills = {o["type"]: o for o in res["orders"]}
        self.assertEqual(fills["Limit"]["price"], 94.0)
        self.assertTrue(fills["Limit"]["fill_time"].startswith("2021-01-06"))
        self.assertEqual(fills["StopMarket"]["price"], 121.0)  # gap open above the stop

    def test_insufficient_buying_power_and_cash_account(self):
        src = """
class A(QCAlgorithm):
    def initialize(self):
        self.set_start_date(2021, 1, 4)
        self.set_end_date(2021, 1, 20)
        self.set_cash(1000)
        self.set_brokerage_model(BrokerageName.DEFAULT, AccountType.CASH)
        self.add_equity("SPY")
        self.n = 0
    def on_data(self, data):
        self.n += 1
        if self.n == 1:
            self.t1 = self.market_order("SPY", 100)   # 10,000 > 1,000 cash
            self.t2 = self.market_order("SPY", -1)    # short in a cash account
            self.debug(f"{self.t1.status} {self.t2.status}")
"""
        res = run(src, {"SPY.US": flat([(100, 100)] * 10)})
        self.assertEqual(res["orders"], [])
        msgs = " ".join(l["msg"] for l in res["logs"])
        self.assertIn("insufficient buying power", msgs)
        self.assertIn("short selling is not allowed", msgs)

    def test_exit_from_fully_invested_cash_account(self):
        src = """
class A(QCAlgorithm):
    def initialize(self):
        self.set_start_date(2021, 1, 4)
        self.set_end_date(2021, 3, 1)
        self.set_brokerage_model(BrokerageName.DEFAULT, AccountType.CASH)
        self.add_equity("SPY")
        self.n = 0
    def on_data(self, data):
        self.n += 1
        if self.n == 1:
            self.set_holdings("SPY", 1.0)
        elif self.n == 5:
            self.liquidate("SPY")
        elif self.n == 8:
            self.set_holdings("SPY", 1.0)
"""
        res = run(src, {"SPY.US": bars(60)})
        self.assertEqual(len(res["orders"]), 3, [l["msg"] for l in res["logs"]])  # the exit is never refused for margin
        self.assertFalse(any("rejected" in l["msg"] for l in res["logs"]))

    def test_liquidate_and_trades(self):
        src = """
class A(QCAlgorithm):
    def initialize(self):
        self.set_start_date(2021, 1, 4)
        self.set_end_date(2021, 2, 1)
        self.add_equity("SPY")
        self.n = 0
    def on_data(self, data):
        self.n += 1
        if self.n == 1:
            self.market_order("SPY", 10)
        elif self.n == 3:
            self.liquidate()
"""
        res = run(src, {"SPY.US": flat([(100, 100), (101, 103), (104, 106), (110, 110)] + [(110, 110)] * 10)})
        self.assertEqual(len(res["trades"]), 1)
        tr = res["trades"][0]
        self.assertEqual((tr["entry_price"], tr["exit_price"], tr["quantity"]), (101.0, 110.0, 10))
        self.assertAlmostEqual(tr["pnl"], 90.0)
        self.assertAlmostEqual(tr["net"], 90.0 - tr["fees"])
        self.assertEqual(res["final_holdings"], [])


class PascalAndHistoryTest(unittest.TestCase):
    def test_pascal_case_algorithm(self):
        src = """
class P(QCAlgorithm):
    def Initialize(self):
        self.SetStartDate(2021, 1, 4)
        self.SetEndDate(2021, 6, 1)
        self.SetCash(50000)
        self.AddEquity("SPY", Resolution.Daily)
        self.fast = self.EMA("SPY", 5, Resolution.Daily)
    def OnData(self, data):
        if self.fast.IsReady and not self.Portfolio.Invested and data.ContainsKey("SPY"):
            self.SetHoldings("SPY", 0.5)
            self.Debug("bought at " + str(self.Securities["SPY"].Price))
"""
        res = run(src, {"SPY.US": bars(150)})
        self.assertEqual(res["status"], "completed", res.get("error"))
        self.assertEqual(len(res["orders"]), 1)
        self.assertAlmostEqual(res["cash"], 50000.0)
        w = res["holdings"]["SPY"][-1]
        self.assertTrue(0.35 < w < 0.65, w)

    def test_history_frame_and_visibility(self):
        src = """
class H(QCAlgorithm):
    def initialize(self):
        self.set_start_date(2021, 3, 1)
        self.set_end_date(2021, 3, 10)
        self.add_equity("SPY")
        h = self.history("SPY", 10, Resolution.DAILY)
        self.debug(f"init {len(h)} {h.index[-1][1].date()} {h['close'].iloc[-1]:.6f}")
        bars = self.history[TradeBar]("SPY", 3)
        self.debug(f"typed {len(bars)} {type(bars[0]).__name__}")
        self.seen = False
    def on_data(self, data):
        if not self.seen:
            self.seen = True
            h = self.history(["SPY"], 2)
            self.debug(f"ondata {h.loc['SPY'].index[-1].date()} {self.time.date()}")
"""
        data = {"SPY.US": bars(80)}
        res = run(src, data)
        self.assertEqual(res["status"], "completed", res.get("error"))
        msgs = [l["msg"] for l in res["logs"] if l["level"] == "debug"]
        prior = [b for b in data["SPY.US"] if b[0] < "2021-03-01"]
        self.assertEqual(msgs[0], f"init 10 {prior[-1][0]} {prior[-1][4]:.6f}")  # nothing on/after the start
        self.assertEqual(msgs[1], "typed 3 TradeBar")
        d, t = msgs[2].split()[1:]
        self.assertEqual(d, t)  # in on_data the current bar is visible

    def test_scheduling_month_start_and_afternoon_fill(self):
        src = """
class S(QCAlgorithm):
    def initialize(self):
        self.set_start_date(2021, 1, 4)
        self.set_end_date(2021, 4, 30)
        self.add_equity("SPY")
        self.schedule.on(self.date_rules.month_start("SPY"), self.time_rules.before_market_close("SPY", 10), self.rebalance)
        self.days = []
    def rebalance(self):
        self.days.append(self.time.strftime("%Y-%m-%d %H:%M"))
        self.market_order("SPY", 1)
    def on_end_of_algorithm(self):
        self.debug(",".join(self.days))
"""
        data = {"SPY.US": bars(90)}
        res = run(src, data)
        days = [l["msg"] for l in res["logs"] if l["level"] == "debug"][0].split(",")
        firsts = {}
        for b in data["SPY.US"]:
            firsts.setdefault(b[0][:7], b[0])
        self.assertEqual([d[:10] for d in days], [firsts[m] for m in ("2021-01", "2021-02", "2021-03", "2021-04")])
        self.assertTrue(all(d.endswith("15:50") for d in days))
        closes = {b[0]: b[4] for b in data["SPY.US"]}
        for o in res["orders"]:  # an afternoon order fills at that day's close
            self.assertAlmostEqual(o["price"], closes[o["fill_time"][:10]])

    def test_warm_up(self):
        src = """
class W(QCAlgorithm):
    def initialize(self):
        self.set_start_date(2021, 6, 1)
        self.set_end_date(2021, 7, 1)
        self.add_equity("SPY")
        self.sma = self.sma("SPY", 30)
        self.set_warm_up(30)
        self.first = None
    def on_data(self, data):
        if self.is_warming_up:
            self.market_order("SPY", 1)   # ignored
            return
        if self.first is None:
            self.first = self.sma.is_ready
            self.debug(f"ready {self.first}")
"""
        res = run(src, {"SPY.US": bars(200)})
        self.assertIn("ready True", [l["msg"] for l in res["logs"]])
        self.assertEqual(res["orders"], [])
        self.assertTrue(res["dates"][0] >= "2021-06-01")


class FrameworkAndParamsTest(unittest.TestCase):
    def test_constant_alpha_equal_weight(self):
        src = """
class F(QCAlgorithm):
    def initialize(self):
        self.set_start_date(2021, 2, 1)
        self.set_end_date(2021, 6, 1)
        self.set_cash(100000)
        self.universe_settings.resolution = Resolution.DAILY
        self.set_universe_selection(ManualUniverseSelectionModel([Symbol.create(t, SecurityType.EQUITY, Market.USA) for t in ["SPY", "QQQ"]]))
        self.set_alpha(ConstantAlphaModel(InsightType.PRICE, InsightDirection.UP, timedelta(days=5)))
        self.set_portfolio_construction(EqualWeightingPortfolioConstructionModel())
        self.set_execution(ImmediateExecutionModel())
        self.set_risk_management(NullRiskManagementModel())
"""
        res = run(src, {"SPY.US": bars(150, 1), "QQQ.US": bars(150, 2)})
        self.assertEqual(res["status"], "completed", res.get("error"))
        self.assertGreater(res["insights"], 0)
        for k in ("SPY", "QQQ"):
            self.assertTrue(0.4 < res["holdings"][k][-1] < 0.6, (k, res["holdings"][k][-1]))

    def test_symbol_substitution_parameters_and_result_shape(self):
        src = OrderAndFillTest.BH
        res = run(src, {"BOVA11": bars(400, 3), "IBOV.IDX": bars(400, 4)},
                  {"symbols": {"SPY": "BOVA11"}, "start": "2021-06-01", "end": "2022-01-31", "cash": 20000})
        self.assertEqual(res["status"], "completed", res.get("error"))
        self.assertEqual(res["securities"][0]["data_id"], "BOVA11")
        self.assertEqual(res["currency"], "BRL")
        self.assertEqual(res["benchmark"]["id"], "IBOV.IDX")
        self.assertEqual(res["start"], "2021-06-01")
        self.assertAlmostEqual(res["cash"], 20000.0)
        self.assertTrue(any("override" in n for n in res["notes"]))
        for key in ("stats", "drawdowns", "monthly", "rolling", "orders", "trades", "holdings", "charts", "logs", "drawdown"):
            self.assertIn(key, res)
        self.assertIn("sharpe", res["stats"])
        self.assertIn("beta", res["stats"])

    def test_plot_and_errors(self):
        src = """
class G(QCAlgorithm):
    def initialize(self):
        self.set_start_date(2021, 1, 4)
        self.set_end_date(2021, 2, 26)
        self.add_equity("SPY")
    def on_data(self, data):
        self.plot("Custom", "Close", data["SPY"].close)
        if self.time.month == 2:
            raise ValueError("boom")
"""
        res = run(src, {"SPY.US": bars(60)})
        self.assertEqual(res["status"], "error")
        self.assertEqual(res["error_kind"], "runtime")
        self.assertIn("boom", res["error"])
        self.assertIn("line", res["traceback"])
        self.assertTrue(res["charts"]["Custom"]["Close"])
        opt = run("class O(QCAlgorithm):\n    def initialize(self):\n        self.add_option('SPY')\n", {})
        self.assertEqual(opt["error_kind"], "unsupported")

    def test_model_imports_and_numpy_standin(self):
        src = """
from Alphas.RsiAlphaModel import RsiAlphaModel
from Portfolio.EqualWeightingPortfolioConstructionModel import EqualWeightingPortfolioConstructionModel
class M(QCAlgorithm):
    def initialize(self):
        self.set_start_date(2021, 3, 1)
        self.set_end_date(2021, 9, 1)
        self.add_equity("SPY")
        self.set_alpha(RsiAlphaModel(5))
        self.set_portfolio_construction(EqualWeightingPortfolioConstructionModel())
        self.debug(str(round(np.mean([1, 2, 3]) + np.std([1, 1, 1]), 3)))
"""
        res = run(src, {"SPY.US": bars(250, 5, sd=0.02)})
        self.assertEqual(res["status"], "completed", res.get("error"))
        self.assertIn("2.0", [l["msg"] for l in res["logs"]])
        bad = run("from Alphas.NoSuchModel import NoSuchModel\nclass X(QCAlgorithm):\n    pass\n", {})
        self.assertEqual(bad["error_kind"], "unsupported")


if __name__ == "__main__":
    unittest.main()
