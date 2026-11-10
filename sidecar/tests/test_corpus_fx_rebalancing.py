from _isolation import TMP as _TMP  # noqa: F401

# Financial corpus (C10), FX conversion and portfolio rebalancing: corpus/fx_rebalancing.json. Values by hand.

import unittest

from corpus import check, check_all, load
from personalbb_worker import backtest, fx, quantdata

CASES = load("fx_rebalancing")


class FxTest(unittest.TestCase):
    def test_cross_rates_triangulate(self):
        c = CASES["FX-CROSS"]
        i, e = c["inputs"], c["expected"]
        ccys = i["ccys"]
        m = fx.cross(i["values_brl"], ccys)
        at = lambda a, b: m[ccys.index(a)][ccys.index(b)]
        for pair in ("EUR/USD", "USD/JPY", "USD/BRL", "BRL/USD"):
            check(self, at(*pair.split("/")), e[pair], c, msg=pair)
        for a in ccys[:4]:
            self.assertEqual(at(a, a), e["diagonal"])
            for b in ccys[:4]:
                for x in ccys[:4]:
                    check(self, at(a, b) * at(b, x), at(a, x), c, msg=f"{a}{b}{x}")
        self.assertIsNone(at("GBP", "USD"))
        self.assertIsNone(at("USD", "GBP"))

    def test_usd_series_to_brl_at_ptax_carried_forward(self):
        c = CASES["FX-TO-BRL"]
        i, e = c["inputs"], c["expected"]
        s = {**i["usd"], "currency": "USD", "ticker": "X.US"}
        out = quantdata.to_brl(s, quantdata.carry(i["ptax"]))
        self.assertEqual(out["currency"], e["currency"])
        self.assertEqual(out["dates"], e["dates"])
        check_all(self, out["close"], e["close"], c, msg="close")
        self.assertEqual([d for d, _ in out["divs"]], [d for d, _ in e["divs"]])
        check_all(self, [a for _, a in out["divs"]], [a for _, a in e["divs"]], c, msg="divs")
        # BRL return = (1 + USD return)(1 + FX return) - 1 over 9 -> 14 Feb
        r_usd, r_fx = 103 / 100 - 1, 4.99 / 4.97 - 1
        check(self, out["tr"][-1] / out["tr"][0] - 1, (1 + r_usd) * (1 + r_fx) - 1, c, msg="BRL return")


class RebalanceTest(unittest.TestCase):
    def test_trade_costs_closed_forms(self):
        for c in (CASES["RB-TRADE-INITIAL"], CASES["RB-TRADE-REBALANCE"]):
            i, e = c["inputs"], c["expected"]
            post, traded = backtest.trade(i["value"], i["current"], i["target"], i["bps"])
            check(self, post, e["post"], c, msg="post")
            check(self, traded, e["traded"], c, msg="traded")
        self.assertAlmostEqual(100 / 1.001, CASES["RB-TRADE-INITIAL"]["expected"]["post"], delta=1e-13)   # aux: hand value

    def test_simulate_equal_weight_rebalance(self):
        c = CASES["RB-SIMULATE-EW"]
        i, e = c["inputs"], c["expected"]
        sim = backtest.simulate(i["dates"], i["px"], {int(k): v for k, v in i["targets"].items()}, i["bps"], i["capital"])
        check_all(self, sim["values"], e["values"], c, msg="values")
        check(self, sim["log"][1]["turnover"], e["turnover_day1"], c, msg="turnover")
        # from cash: 1/2 x (|0 - 1| cash + |0.5 - 0| A + |0.5 - 0| B) = 1.0 (the metrics exclude this initial purchase)
        check(self, sim["log"][0]["turnover"], 1.0, c, msg="initial turnover")
        hold = backtest.simulate(i["dates"], i["px"], {0: {"A": 0.5, "B": 0.5}}, i["bps"], i["capital"])
        check(self, hold["values"][-1], e["buy_and_hold_last"], c, msg="buy and hold")

    def test_schedule(self):
        c = CASES["RB-SCHEDULE"]
        for rebal in c["inputs"]["rebal"]:
            check(self, backtest.schedule(c["inputs"]["dates"], 0, rebal), c["expected"][rebal], c, msg=rebal)


if __name__ == "__main__":
    unittest.main()
