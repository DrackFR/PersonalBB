"""Acceptance checks for LAB 10, 11, 18, 24, 26 and 27 with hand-computed numbers. No network, no state."""
from _isolation import TMP as _TMP  # noqa: F401

import copy
import json
import math
import random
import unittest
from unittest.mock import patch

from personalbb_worker import garch, lab_market as m, mt5feed, orderbook
from personalbb_worker.lab_market_models import _kelly

t = m._time


def example(k):
    return copy.deepcopy(m.TOOLS[k]["example"])


def finite(result):
    json.dumps(result, allow_nan=False)
    return result


class ReplayTests(unittest.TestCase):
    def base(self, events, **kw):
        return {**dict(symbol="TEST3", venue="Exemplo", gap_seconds=10, bucket_minutes=1, events=events), **kw}

    def test_observation_inference_clock_and_gap(self):
        events = [
            dict(type="book", received_at=t(0), seq=1, bid=10, bid_qty=300, ask=10.02, ask_qty=100),
            # Source clock 0.5 s ahead of receipt: a warning only, the book stays valid.
            dict(type="trade", time=t(1.5), received_at=t(1), seq=2, price=10.02, qty=5, trade_id="a"),
            # 29 s without receipt (> gap_seconds 10): the earlier book must not be carried across.
            dict(type="trade", time=t(29.9), received_at=t(30), seq=3, price=10.05, qty=7, trade_id="b"),
            dict(type="book", received_at=t(31), seq=4, bid=10.04, bid_qty=100, ask=10.06, ask_qty=100),
        ]
        r = finite(m.replay(self.base(events)))
        rows = r["replay"]
        self.assertEqual(rows[0]["book_basis"], "observado")
        self.assertEqual(rows[1]["book_basis"], "último observado")
        self.assertEqual(rows[1]["best_bid"], 10)
        self.assertEqual(rows[1]["book_age_ms"], 1000)
        self.assertEqual(rows[1]["latency_ms"], -500)
        self.assertFalse(rows[1]["gap"])
        self.assertIsNone(rows[2]["book_basis"])
        self.assertNotIn("best_bid", rows[2])
        self.assertTrue(rows[2]["gap"])
        # imbalance = (100 - 100) / 200 = 0 on the fresh book after the gap.
        self.assertEqual(rows[3]["imbalance"], 0)
        self.assertEqual(r["continuity_breaks"], 1)
        self.assertEqual([g["breaks_continuity"] for g in r["gaps"]], [False, True])
        self.assertFalse(r["continuous_sequence"])
        # Trade b (origin 13:00:29.9) lies in bucket 13:00, which overlaps the receipt gap 0 s..30 s.
        self.assertTrue(r["volume"][0]["partial"])

    def test_queue_is_never_inferred(self):
        events = [dict(type="book", received_at=t(i), seq=i + 1, bid=10, bid_qty=1 + i, ask=11, ask_qty=1)
                  for i in range(3)]
        r = m.replay(self.base(events))
        self.assertTrue(r["continuous_sequence"])
        self.assertFalse(r["queue_observable"])
        self.assertIsNone(r["queue_position"])
        self.assertNotIn("sequência", r["queue_reason"])
        events[1].pop("seq")
        r = m.replay(self.base(events))
        self.assertFalse(r["continuous_sequence"])
        self.assertIsNone(r["queue_position"])
        self.assertIn("sequência", r["queue_reason"])

    def test_auction_and_halt_withhold_spread(self):
        events = [dict(type="auction", received_at=t(0)),
                  dict(type="book", received_at=t(1), bid=10.1, bid_qty=50, ask=10, ask_qty=40),
                  dict(type="resume", received_at=t(2)),
                  dict(type="book", received_at=t(3), bid=10, bid_qty=30, ask=10.04, ask_qty=10),
                  dict(type="halt", received_at=t(4)),
                  dict(type="book", received_at=t(5), bid=10, bid_qty=30, ask=10.04, ask_qty=10)]
        rows = m.replay(self.base(events))["replay"]
        self.assertEqual(rows[1]["phase"], "auction")
        self.assertEqual(rows[1]["best_bid"], 10.1)
        self.assertIsNone(rows[1]["spread"])
        self.assertIsNone(rows[1]["imbalance"])
        self.assertNotIn("best_bid", rows[2])  # resume clears the auction book
        # Open market: spread 0.04, imbalance (30 - 10) / 40 = 0.5.
        self.assertAlmostEqual(rows[3]["spread"], .04)
        self.assertEqual(rows[3]["imbalance"], .5)
        self.assertNotIn("best_bid", rows[4])
        self.assertIsNone(rows[5]["spread"])

    def test_volume_curve_and_cut_by_receipt(self):
        events = [dict(type="trade", time=t(1), received_at=t(1.1), price=10, qty=100, trade_id="1"),
                  dict(type="trade", time=t(50), received_at=t(50.1), price=10, qty=50, trade_id="2"),
                  dict(type="trade", time=t(130), received_at=t(130.1), price=10, qty=30, trade_id="3"),
                  # Executed before the cut but received after it: must be invisible at the cut.
                  dict(type="trade", time=t(140), received_at=t(200), price=10, qty=999, trade_id="4")]
        r = m.replay(self.base(events, gap_seconds=1000, as_of=t(150)))
        # Bucket 13:00 = 100 + 50, bucket 13:02 = 30; shares 150/180 and 180/180.
        self.assertEqual([(b["volume"], b["trades"], b["cumulative"]) for b in r["volume"]],
                         [(150, 2, 150), (30, 1, 180)])
        self.assertAlmostEqual(r["volume"][0]["share"], 150 / 180)
        self.assertEqual(r["volume"][1]["share"], 1)
        self.assertEqual(r["events_used"], 3)
        self.assertNotIn(999, [row.get("qty") for row in r["replay"]])

    def test_pre_1970_and_malformed_input(self):
        events = [dict(type="trade", time="1969-12-31T23:59:30Z", received_at="1969-12-31T23:59:31Z",
                       price=1, qty=1, trade_id="x")]
        r = m.replay(self.base(events))
        self.assertEqual(r["volume"][0]["bucket_utc"], "1969-12-31T23:59:00Z")
        bad = [dict(type="book", received_at=t(0), bid=10, ask=11, ask_qty=1),
               dict(type="book", received_at=t(0), bids=[dict(px=10, sz=1), dict(px=10, sz=2)]),
               dict(type="trade", received_at=t(0), price=1, qty=1),
               dict(type="trade", time="2026-01-15T13:00:00", received_at=t(0), price=1, qty=1),
               dict(type="unknown", received_at=t(0))]
        for row in bad:
            with self.subTest(row), self.assertRaises(ValueError):
                m.replay(self.base([row]))
        with self.assertRaisesRegex(ValueError, "bid_qty"):
            m.replay(self.base([bad[0]]))


class CaptureTests(unittest.TestCase):
    def test_failed_source_is_reported_as_failure_not_contract_change(self):
        with patch.object(orderbook, "dom", return_value={"error": "timeout", "venue": "A"}), \
                patch.object(orderbook, "tas", return_value={"venue": "B", "trades": []}), \
                patch.object(orderbook, "resolve", side_effect=AssertionError("no network")):
            with self.assertRaisesRegex(ValueError, "falha"):
                m.capture(dict(symbol="HL-BTC.PERP", retention_confirmed=True))

    def test_bounded_and_malformed_rows_are_dropped_not_invented(self):
        book = dict(venue="Hyperliquid", coin="BTC", source="hl", fixture=False, time=1768482000000,
                    bids=[dict(px=10, sz=1), dict(px=None, sz=1)] + [dict(px=9 - i * .1, sz=1) for i in range(30)],
                    asks=[dict(px=11, sz=0)])
        trades = [dict(time=1768482000000 - i, px=10, sz=1, side="buy", tid=i) for i in range(100)]
        trades[0]["px"] = "x"
        with patch.object(orderbook, "dom", return_value=book), \
                patch.object(orderbook, "tas", return_value=dict(venue="Hyperliquid", coin="BTC", trades=trades)):
            r = finite(m.capture(dict(symbol="HL-BTC.PERP", retention_confirmed=True, depth=5, limit=10)))
        bk = r["events"][0]
        self.assertEqual(len(bk["bids"]), 4)  # 5 levels read, the None price dropped
        self.assertEqual(bk["asks"], [])
        self.assertEqual(bk["omitted_levels"], 2)
        self.assertEqual(len(r["events"]) - 1, 9)  # 10 trades read, one malformed
        self.assertEqual(r["malformed_trades"], 1)
        self.assertFalse(r["fixture"])
        self.assertEqual(bk["time"], "2026-01-15T13:00:00Z")  # exchange book time kept for Hyperliquid

    def test_no_capture_without_explicit_confirmation(self):
        with patch.object(orderbook, "dom") as dom, patch.object(mt5feed, "book") as book:
            for flag in (None, False, "true", 1):
                with self.assertRaises(ValueError):
                    m.capture(dict(symbol="DEMO3", retention_confirmed=flag))
            dom.assert_not_called()
            book.assert_not_called()


class ExecutionTests(unittest.TestCase):
    def test_partial_sell_decomposition_by_hand(self):
        d = dict(symbol="TEST3", currency="BRL", side="sell", mode="actual", multiplier=2, quantity=100,
                 decision_at=t(0), decision_price=50, arrival_at=t(1), arrival_price=49.5,
                 end_at=t(10), end_price=48, max_quote_age_ms=1000, order_fee=1,
                 fills=[dict(id="1", time=t(2), quote_at=t(1.8), qty=40, price=49.2, fee=.5, bid=49.3, ask=49.5)])
        r = finite(m.execution(d))
        # Sell, sign -1, multiplier 2, 40 filled, mid 49.4, touch = bid 49.3:
        # delay    = -1 * 40 * 2 * (49.5 - 50)  = 40
        # move     = -1 * (49.4 - 49.5) * 2 * 40 = 8
        # spread   = -1 * (49.3 - 49.4) * 2 * 40 = 8
        # slippage = -1 * (49.2 - 49.3) * 2 * 40 = 8
        # opportunity on 60 unfilled = -1 * 60 * 2 * (48 - 50) = 240; fees 1 + 0.5 = 1.5
        expected = dict(delay=40, market_move=8, spread=8, slippage=8, opportunity=240, fees=1.5)
        for key, value in expected.items():
            self.assertAlmostEqual(r[key], value, places=9, msg=key)
        self.assertAlmostEqual(r["shortfall"], 305.5, places=9)
        self.assertAlmostEqual(r["shortfall_bps"], 305.5 / (50 * 100 * 2) * 1e4, places=9)
        self.assertEqual(r["remaining"], 60)
        self.assertEqual(r["residual"], 0)

    def test_full_buy_two_fills_and_vwap_window(self):
        d = dict(symbol="X", currency="USD", side="buy", quantity=10, decision_at=t(0), decision_price=20,
                 arrival_at=t(1), arrival_price=20.1, end_at=t(9), end_price=25, order_fee=0,
                 fills=[dict(time=t(2), quote_at=t(2), qty=4, price=20.3, fee=0, bid=20.1, ask=20.2),
                        dict(time=t(3), quote_at=t(2.5), qty=6, price=20.25, fee=0, bid=20.15, ask=20.25)],
                 tape=[dict(time=t(.5), price=1, qty=1000), dict(time=t(2), price=20.3, qty=4),
                       dict(time=t(3), price=20.25, qty=6), dict(time=t(9.5), price=99, qty=1000)])
        r = m.execution(d)
        # Paid 4 * 20.3 + 6 * 20.25 = 202.7 against 10 * 20 = 200: shortfall 2.7, nothing unfilled.
        self.assertAlmostEqual(r["shortfall"], 2.7, places=9)
        self.assertEqual(r["opportunity"], 0)
        # delay 10 * 0.1 = 1; move 4*(20.15-20.1) + 6*(20.2-20.1) = 0.8; spread 4*.05 + 6*.05 = 0.5;
        # slippage 4*(20.3-20.2) + 0 = 0.4 -> 2.7.
        for key, value in dict(delay=1, market_move=.8, spread=.5, slippage=.4).items():
            self.assertAlmostEqual(r[key], value, places=9, msg=key)
        # VWAP only inside arrival..end: (4*20.3 + 6*20.25) / 10 = 20.27, so cost_vs_vwap = 0.
        self.assertAlmostEqual(r["observed_vwap"], 20.27, places=9)
        self.assertAlmostEqual(r["cost_vs_vwap"], 0, places=9)

    def test_refuse_fill_before_signal_and_stale_simulated_quote(self):
        d = example("11")
        with self.assertRaisesRegex(ValueError, "decisão"):
            m.execution(dict(d, fills=[dict(d["fills"][0], time=t(-1), quote_at=t(-1.1))]))
        d["mode"] = "simulated"
        sim = dict(d["fills"][0], available=100)
        sim.pop("price")
        with self.assertRaisesRegex(ValueError, "vencida"):
            m.execution(dict(d, fills=[dict(sim, quote_at=t(.5))]))  # 1.5 s old > 1000 ms
        with self.assertRaisesRegex(ValueError, "chegada"):
            m.execution(dict(d, max_quote_age_ms=5000, fills=[dict(sim, quote_at=t(.5))]))  # before arrival


class CapacityTests(unittest.TestCase):
    def test_low_liquidity_partial_orders_by_hand(self):
        r = finite(m.capacity(example("18")))
        s = r["scenarios"][2]  # capital 200000, volume x0.25, costs x2
        # TEST3: target trunc(0.5*200000/1000)*100 = 10000; cap floor(25000*0.1/100)*100 = 2500.
        # TEST4: target -5000, borrow 1500 -> -1500; cap floor(4500*0.1/100)*100 = 400 -> -400.
        rows = {p["symbol"]: p for p in r["positions"] if p["case"] == 3}
        self.assertEqual((rows["TEST3"]["final"], rows["TEST3"]["unfilled_delta"]), (2500, 7500))
        self.assertEqual((rows["TEST4"]["final"], rows["TEST4"]["unfilled_delta"]), (-400, -4600))
        cost = (25000 * (4 + 32 * math.sqrt(.1)) * 2 + 8000 * (4 + 32 * math.sqrt(400 / 4500)) * 2) / 10000
        borrow = 400 * 20 * .08 * 21 / 365
        self.assertAlmostEqual(s["trading_cost"], cost, places=9)
        self.assertAlmostEqual(s["borrow_cost"], borrow, places=9)
        self.assertAlmostEqual(s["turnover"], 33000 / 200000)
        self.assertAlmostEqual(s["fill_rate"], 33000 / 200000)
        self.assertEqual(s["incomplete"], 2)
        # Before costs: 2500*10*0.03 + (-400)*20*(-0.01) = 750 + 80 = 830.
        self.assertAlmostEqual(s["net_return"], (830 - borrow - cost) / 200000, places=12)

    def test_cost_sensitive_capital_range(self):
        asset = dict(symbol="A", price=10, volume=10**7, lot=1, known_at=t(-60), target_weight=1,
                     prior_weight=0, forward_return=.0005)
        d = dict(as_of=t(), hold_days=1, participation=1, cost_bps=4, impact_bps=0, assets=[asset],
                 scenarios=[dict(capital=10000, cost_factor=.5), dict(capital=20000), dict(capital=40000)])
        r = m.capacity(d)
        # Gross 0.05% of capital. Cost 4 bps: free 5 vs doubled 5 - 8 < 0 -> sensitive.
        # At cost x0.5 (2 bps) doubled is 5 - 4 > 0 -> not sensitive.
        self.assertEqual([s["cost_sensitive"] for s in r["scenarios"]], [False, True, True])
        self.assertEqual((r["cost_sensitive_from"], r["cost_sensitive_to"]), (20000, 40000))
        self.assertAlmostEqual(r["scenarios"][1]["net_return"], (10 - 8) / 20000)

    def test_unverified_borrow_never_silently_assumed(self):
        d = example("18")
        short = {k: v for k, v in d["assets"][1].items() if not k.startswith("borrow")}
        r = m.capacity(dict(d, assets=[short]))
        self.assertEqual(r["excluded_shorts"], "TEST4")
        with self.assertRaisesRegex(ValueError, "assumed_borrow_qty"):
            m.capacity(dict(d, strict=False, assets=[short]))
        r = m.capacity(dict(d, strict=False, assets=[dict(short, assumed_borrow_qty=200, assumed_borrow_annual=.1)]))
        self.assertEqual(r["assumed_borrow"], "TEST4")
        self.assertEqual(r["positions"][1]["final"], -200)


class BasisTests(unittest.TestCase):
    def test_components_and_forecast_never_counted(self):
        d = example("24")
        r = finite(m.basis(d))
        # Spot 10 x (104 - 100) = 40, future -10 x (105 - 102) = -30 -> 10.
        # Execution: 10 x (100 - 100.1) + (-10) x (102 - 101.9) = -2. Funding 1, fees 0.2 -> 8.8.
        self.assertAlmostEqual(r["basis_and_delta_pnl"], 10)
        self.assertAlmostEqual(r["execution_vs_mark"], -2)
        self.assertAlmostEqual(r["net_pnl"], 8.8)
        self.assertAlmostEqual(r["reconciliation"], 0)
        for status in ("forecast", "Forecast", "predicted"):
            changed = copy.deepcopy(d)
            changed["events"][4].update(status=status, amount=1e6)
            self.assertAlmostEqual(m.basis(changed)["net_pnl"], 8.8)
        changed["events"][4]["status"] = "pending"
        with self.assertRaises(ValueError):
            m.basis(changed)

    def test_margin_shortfall(self):
        r = m.basis(example("24"))
        # free = collateral - spot value + net P&L - 10% of |future| x future mark. Lowest at the end:
        # 1500 - 10 x 104 + 8.8 - 0.1 x 10 x 105 = 363.8 (after both fills it was 1500 - 1000 - 2.2 - 102 = 395.8).
        self.assertAlmostEqual(r["minimum_free_collateral"], 363.8)
        self.assertFalse(r["margin_shortfall"])
        # Collateral 1000: after the spot buy, 1000 - 10*100 + (1000 - 1001 - 0.1) - 0 = -1.1.
        r = m.basis(dict(example("24"), collateral=1000))
        self.assertTrue(r["margin_shortfall"])
        self.assertEqual(r["first_shortfall_at"], t(1))
        self.assertAlmostEqual(r["minimum_free_collateral"], 363.8 - 500)

    def test_stale_mark_blocks_result(self):
        d = dict(example("24"), as_of=t(3602 + 61))
        self.assertIsNone(m.basis(d)["net_pnl"])


class SizingTests(unittest.TestCase):
    def strong(self, **kw):
        rows = [dict(time=t(i * 86400), net_return=x, out_of_sample=True)
                for i, x in enumerate([.02, .02, -.01] * 20)]
        return dict(example("26"), returns=rows, **kw)

    def test_kelly_by_hand(self):
        # p = 2/3 at +2%, 1/3 at -1%: (2/3)(.02)/(1+.02w) = (1/3)(.01)/(1-.01w) -> w = 50.
        self.assertAlmostEqual(_kelly([.02, .02, -.01], 0, 100), 50, places=3)

    def test_uncertain_edge_withholds_size(self):
        r = finite(m.sizing(example("26")))
        self.assertFalse(r["all_supported"])
        for est in r["uncertainty"]:
            self.assertIsNone(est["estimate"])
            self.assertIn("zero", est["reason"])
            self.assertLessEqual(est["fraction_p05"], est["fraction_p50"])
        kelly = [c for c in r["comparisons"] if c["policy"] == "fractional_kelly"]
        self.assertTrue(all(c["exposure"] is None and "insuficiente" in c["status"] for c in kelly))
        no_losses = dict(example("26"), returns=[dict(r, net_return=abs(r["net_return"]) + .001)
                                                 for r in example("26")["returns"]])
        est = m.sizing(no_losses)["uncertainty"][0]
        self.assertIsNone(est["estimate"])
        self.assertIn("sem ganhos ou sem perdas", est["reason"])

    def test_supported_edge_is_capped_and_deterministic(self):
        d = self.strong(max_exposure=1, fixed_exposure=.5, kelly_fraction=.5,
                        scenarios=[dict(block=1), dict(block=3, win_haircut=.3, loss_factor=2)])
        r = finite(m.sizing(d))
        first = r["uncertainty"][0]
        self.assertTrue(first["evidence"], first["reason"])
        # Full Kelly 50 x 0.5 is far above the cap: the estimate is the pre-declared cap 1.
        self.assertEqual(first["estimate"], 1)
        self.assertTrue(all(c["exposure"] is None or c["exposure"] <= 1 for c in r["comparisons"]))
        for c in r["comparisons"]:
            if c["exposure"] is not None:
                self.assertLessEqual(c["return_cvar05"], c["return_p05"])
        # p = 2/3 - 0.3 with losses doubled to -2%: (0.3667)(.02) < (0.6333)(.02) -> no edge.
        self.assertFalse(r["uncertainty"][1]["evidence"])
        self.assertEqual(r, m.sizing(copy.deepcopy(d)))
        self.assertNotEqual(r, m.sizing(dict(d, seed=18)))


def _bars(n, seed=5):
    rng = random.Random(seed)
    return [{"time": t(300 * i), "session": "s", "log_return": rng.gauss(0, .001 * (1 + (i > n // 2)))}
            for i in range(n)]


class VolatilityTests(unittest.TestCase):
    def test_no_lookahead_when_future_bars_change(self):
        d = example("27")
        a = finite(m.volatility(d))
        cut = 40
        changed = copy.deepcopy(d)
        for bar in changed["bars"][cut + 1:]:
            bar["log_return"] = bar["log_return"] * 7 + .01
        changed["bars"][-1]["stale"] = True
        b = m.volatility(changed)
        stop = d["bars"][cut]["time"]
        before = [row for row in a["filtered"] if row["time"] <= stop]
        self.assertEqual(before, [row for row in b["filtered"] if row["time"] <= stop])
        self.assertEqual([r for r in a["rolling"] if r["time"] <= stop], [r for r in b["rolling"] if r["time"] <= stop])
        keys = ("variance", "low", "high", "regime")
        self.assertEqual([tuple(f[k] for k in keys) for f in a["forecasts"] if f["time"] <= stop],
                         [tuple(f[k] for k in keys) for f in b["forecasts"] if f["time"] <= stop])
        self.assertNotEqual(a["filtered"][-5:], b["filtered"][-5:])

    def test_baseline_scores_and_rolling_windows(self):
        r = m.volatility(example("27"))
        models = {s["model"] for s in r["scores"]}
        self.assertEqual(models, {"SV", "GARCH", "rolling"})
        for s in r["scores"]:
            if s["model"] == "rolling":
                self.assertEqual(s["qlike_minus_baseline"], 0)
        last = r["rolling"][-1]
        self.assertAlmostEqual(last["SV_minus_baseline"], last["qlike_SV"] - last["qlike_rolling"])
        self.assertLessEqual(last["n"], example("27")["window"])
        self.assertEqual((r["dropped_opening"], r["dropped_stale"]), (1, 0))

    def test_garch_fallbacks(self):
        d = dict(example("27"), bars=_bars(200), train=150, horizon=1, particles=32, skip_opening=False)
        with patch.object(garch, "fit", side_effect=ValueError("x")):
            self.assertIn("falhou", m.volatility(d)["garch_method"])
        self.assertIn("menos de", m.volatility(example("27"))["garch_method"])
        fitted = finite(m.volatility(d))
        self.assertLess(fitted["garch_alpha"] + fitted["garch_beta"], 1)


class RobustnessTests(unittest.TestCase):
    def test_bad_values_raise_value_error_only(self):
        bad = (None, "x", True, math.nan, math.inf, [], {}, -1e300)
        for key, tool in m.TOOLS.items():
            ex = tool["example"]
            targets = [(k,) for k in ex] + [(k, 0, f) for k, v in ex.items()
                                            if isinstance(v, list) and v and isinstance(v[0], dict) for f in v[0]]
            for path in targets:
                for value in bad:
                    data = copy.deepcopy(ex)
                    node = data
                    for p in path[:-1]:
                        node = node[p]
                    node[path[-1]] = value
                    try:
                        finite(tool["run"](data))
                    except ValueError:
                        pass

    def test_worst_case_sizes_are_refused_before_work(self):
        d = dict(example("26"), paths=3000, horizon=504, scenarios=[dict(block=1)] * 20)
        with self.assertRaisesRegex(ValueError, "paths"):
            m.sizing(d)
        d = dict(example("27"), particles=1000, horizon=24)
        d["bars"] = d["bars"] * 1
        d["bars"] = [dict(b, time=t(300 * i)) for i, b in enumerate(d["bars"] * 50)]
        with self.assertRaisesRegex(ValueError, "particles"):
            m.volatility(d)


if __name__ == "__main__":
    unittest.main()
