"""Market laboratory acceptance tests. No network, no account, no production state."""
from _isolation import TMP as _TMP  # noqa: F401

import copy
import json
import math
import unittest
from unittest.mock import patch

from personalbb_worker import lab_market as m, mt5feed, orderbook
from personalbb_worker.lab_market_models import _path, _kelly

t = m._time


def example(k):
    return copy.deepcopy(m.TOOLS[k]["example"])


class MarketTests(unittest.TestCase):
    def test_examples_are_deterministic_finite_and_immutable(self):
        for key, tool in m.TOOLS.items():
            with self.subTest(key):
                data = example(key)
                a = tool["run"](data)
                self.assertEqual(a, tool["run"](example(key)))
                self.assertEqual(data, tool["example"])
                json.dumps(a, allow_nan=False)
                with self.assertRaises(ValueError):
                    tool["run"]({})

    def test_replay_receipt_cutoff_and_phases(self):
        d = example("10")
        d["as_of"] = t(2)
        result = m.replay(d)
        self.assertEqual(result["volume"], [])
        self.assertEqual(result["replay"][0]["phase"], "auction")
        self.assertEqual(result["replay"][-1]["imbalance"], -.2)
        self.assertAlmostEqual(result["replay"][-1]["spread"], .02)
        self.assertEqual(len(result["depth"]), 2)
        d.pop("as_of")
        result = m.replay(d)
        self.assertFalse(result["queue_observable"])
        self.assertFalse(result["continuous_sequence"])
        self.assertIn("sequência", result["gaps"][0]["issue"])
        self.assertEqual(result["volume"][0]["cumulative"], 100)
        self.assertNotIn("best_bid", result["replay"][4])
        self.assertEqual(result["replay"][-1]["imbalance"], .5)

    def test_capture_gate_and_no_crypto_fallback(self):
        with patch.object(orderbook, "dom") as dom, patch.object(mt5feed, "serves", return_value=False):
            with self.assertRaises(ValueError):
                m.capture({"symbol": "DEMO3", "retention_confirmed": "true"})
            with self.assertRaises(ValueError):
                m.capture({"symbol": "TEST3", "retention_confirmed": True})
            dom.assert_not_called()

    def test_capture_double_poll_deduplication_and_clock(self):
        book = dict(venue="B3", coin="TEST3", bids=[dict(px=10, sz=500)], asks=[dict(px=11, sz=100)],
                    time=1768482000000, source="private broker name", fixture=False)
        tr = dict(time=1768482000000, px=10, sz=2, side=None, tid=None)
        with patch.object(mt5feed, "serves", return_value=True), patch.object(mt5feed, "book", return_value=book), \
                patch.object(mt5feed, "tas", return_value={**book, "trades": [tr, tr]}):
            a = m.capture(dict(symbol="TEST3", retention_confirmed=True))
            self.assertNotIn("private broker", str(a))
            self.assertIsNone(a["events"][0]["time"])
            a["events"] += copy.deepcopy(a["events"])
            result = m.replay(a)
            self.assertEqual(result["volume"][0]["volume"], 4)
            self.assertEqual(result["duplicates_removed"], 2)
            self.assertEqual(result["inferred_ids"], 2)
            self.assertFalse(result["continuous_sequence"])

    def test_demo_and_stale_feed(self):
        data = m.capture(dict(symbol="DEMO3", retention_confirmed=True, limit=10))
        self.assertTrue(data["fixture"])
        self.assertTrue(m.replay(data)["fixture"])
        with patch.object(orderbook, "dom", return_value={"stale": True}), patch.object(orderbook, "tas", return_value={}):
            with self.assertRaisesRegex(ValueError, "vencido"):
                m.capture(dict(symbol="HL-BTC.PERP", retention_confirmed=True))

    def test_replay_disconnect_and_no_cross_contract_splice(self):
        d = example("10")
        d["events"][4]["type"] = "disconnect"
        self.assertIn("interrupção", m.replay(d)["gaps"][0]["issue"])
        d["events"][-1]["instrument"] = "OTHER"
        with self.assertRaises(ValueError):
            m.replay(d)

    def test_partial_buy_shortfall_and_window(self):
        d = example("11")
        d["tape"] += [dict(time=t(0), qty=1000000, price=900), dict(time=t(7), qty=5000, price=20)]
        a = m.execution(d)
        self.assertEqual((a["delay"], a["market_move"], a["spread"], a["slippage"]), (60, 15, 15, 30))
        self.assertEqual(a["opportunity"], 120)
        self.assertEqual(a["shortfall"], 241)
        self.assertEqual(a["observed_vwap"], 101.6)
        self.assertEqual(a["cost_vs_vwap"], 24)
        self.assertEqual(a["residual"], 0)
        d["tape"][0]["gap_before"] = True
        self.assertIsNone(m.execution(d)["cost_vs_vwap"])

    def test_full_sell_and_full_buy(self):
        d = dict(example("11"), quantity=60, multiplier=3)
        for side, cost in (("sell", -359), ("buy", 361)):
            result = m.execution(dict(d, side=side))
            self.assertEqual(result["shortfall"], cost)
            self.assertEqual(result["remaining"], 0)
            self.assertEqual(result["residual"], 0)
        a = m.execution(dict(d, fills=[]))
        self.assertEqual(a["opportunity"], 540)
        self.assertIsNone(a["avg_price"])

    def test_reject_impossible_fills(self):
        d = example("11")
        for changes in (dict(time=t(-2)), dict(time=t(8)), dict(quote_at=t(0)), dict(stale=True),
                        dict(quote_at=t(4)), dict(qty=110), dict(currency="EUR"), dict(ask=100)):
            with self.subTest(changes), self.assertRaises(ValueError):
                m.execution(dict(d, fills=[{**d["fills"][0], **changes}]))
        d["mode"] = "simulated"
        row = d["fills"][0]
        row.pop("price")
        row["available"] = 30
        with self.assertRaises(ValueError):
            m.execution(d)
        row["available"] = 100
        self.assertEqual(m.execution(d)["avg_price"], row["ask"])
        d["fills"].append(dict(row, qty=5, id="B"))
        with self.assertRaises(ValueError):
            m.execution(d)

    def test_borrow_age_restricted_coverage_and_liquidity(self):
        d = example("18")
        a = m.capacity(d)
        self.assertEqual(a["scenarios"][0]["fill_rate"], 1)
        self.assertLess(a["scenarios"][2]["fill_rate"], a["scenarios"][1]["fill_rate"])
        self.assertAlmostEqual(a["scenarios"][1]["borrow_cost"], 1500 * 20 * .08 * 21 / 365)
        for override in [dict(borrow_at=t(10)), dict(borrow_at=t(-5*86400)), dict(borrow_source=""),
                         dict(borrow_qty=None)]:
            short = dict(d["assets"][1], **override)
            b = m.capacity(dict(d, assets=[short]))
            self.assertEqual(b["positions"][0]["borrow"], "excluded")
            self.assertEqual(b["positions"][0]["final"], 0)
            self.assertEqual(b["scenarios"][0]["borrow_cost"], 0)
        d["assets"][0]["known_at"] = t(1)
        with self.assertRaises(ValueError):
            m.capacity(d)

    def test_capacity_forward_returns_do_not_affect_execution(self):
        d = example("18")
        original = m.capacity(d)
        d["assets"][0]["forward_return"] = -.9
        stressed = m.capacity(d)
        self.assertEqual([v["final"] for v in original["positions"]], [v["final"] for v in stressed["positions"]])
        self.assertNotEqual(original["scenarios"][0]["net_return"], stressed["scenarios"][0]["net_return"])

    def test_basis_accounts_for_signed_cash_and_partial_outage(self):
        d = example("24")
        a = m.basis(d)
        self.assertAlmostEqual(a["net_pnl"], 8.8)
        self.assertAlmostEqual(a["reconciliation"], 0)
        self.assertEqual(a["open_delta"], 0)
        self.assertEqual(a["funding_settled"], 1)
        self.assertEqual(a["margin_required"], 105)
        self.assertEqual(a["ignored"][0]["id"], "C")
        d["events"].extend([dict(time=t(3603), type="halt", leg="spot"),
                            dict(time=t(3605), type="funding", leg="future", id="E", amount=-.3, status="settled")])
        a = m.basis(d)
        self.assertIsNone(a["net_pnl"])
        self.assertAlmostEqual(a["funding_settled"], .7)
        d["events"].append(dict(time=t(3606), type="resume", leg="spot"))
        self.assertIsNone(m.basis(d)["net_pnl"])
        d["events"].append(dict(time=t(3607), type="mark", leg="spot", mark=104))
        self.assertAlmostEqual(m.basis(d)["net_pnl"], 8.5)

    def test_basis_close_without_open_mark_and_duplicate_settlement(self):
        d = example("24")
        d["events"].extend([dict(time=t(3603), type="fill", leg="spot", id="E", qty=-10, price=104, fee=0),
                            dict(time=t(3604), type="fill", leg="future", id="F", qty=10, price=105, fee=0)])
        d["as_of"] = t(86400)
        a = m.basis(d)
        self.assertAlmostEqual(a["net_pnl"], 8.8)
        self.assertAlmostEqual(a["reconciliation"], 0)
        d["events"].append(d["events"][5])
        with self.assertRaises(ValueError):
            m.basis(d)

    def test_kelly_point_and_uncertainty(self):
        self.assertAlmostEqual(_kelly([.5, .5, .5, -.5], 0, 2), 1, places=6)
        self.assertAlmostEqual(_kelly([.5, .5, .5, -.5], .25, 2), 0)
        self.assertIsNone(_kelly([.1]*12, 0, 2))
        d = example("26")
        a = m.sizing(d)
        self.assertFalse(a["all_supported"])
        self.assertTrue(all(v["exposure"] is None or v["exposure"] <= d["max_exposure"] for v in a["comparisons"]))
        # Uncertain edge: point estimate withheld, but the haircut still lowers the resampled fraction.
        self.assertIsNone(a["uncertainty"][0]["estimate"])
        self.assertLess(a["uncertainty"][1]["fraction_p50"], a["uncertainty"][0]["fraction_p50"])
        d["returns"][0]["out_of_sample"] = False
        with self.assertRaises(ValueError):
            m.sizing(d)
        self.assertEqual(_path([.2, -.5, 1.0], 1), (1.2-1, .5, 1, False))
        self.assertEqual(_path([.2, -.5, 1.0], 2), (-1, 1, 2, True))

    def test_filtered_variance_and_interval_are_causal(self):
        d = example("27")
        a = m.volatility(d)
        self.assertEqual(len(a["filtered"]), 44)
        self.assertEqual(a["dropped"], 1)
        self.assertTrue(all(v["interval_n"] > 0 for v in a["scores"] if v["regime"] == "all"))
        d["bars"][-1]["log_return"] = .3
        b = m.volatility(d)
        self.assertEqual(a["filtered"][:-1], b["filtered"][:-1])
        self.assertEqual(a["rolling"][:-3], b["rolling"][:-3])
        self.assertNotEqual(a["filtered"][-1], b["filtered"][-1])
        self.assertNotEqual(a["scores"], b["scores"])
        for old, new in zip(a["forecasts"][:-3], b["forecasts"][:-3]):
            self.assertEqual((old["variance"], old["low"], old["high"]), (new["variance"], new["low"], new["high"]))
        first = a["forecasts"][0]
        rv = sum(x["log_return"]**2 for x in d["bars"][21:23])
        self.assertAlmostEqual(first["realized"], rv)
        self.assertAlmostEqual(first["qlike"], math.log(first["variance"]) + rv / first["variance"])

    def test_gap_and_session_excluded_from_scores(self):
        d = example("27")
        d["bars"][21]["stale"] = True
        d["bars"][28]["session"] = "new"
        r = m.volatility(d)
        self.assertEqual(r["forecasts"][0]["status"], "gap_or_session")
        self.assertTrue(any(x["status"] == "gap_or_session" and x["time"] == t(27*300) for x in r["forecasts"]))
        d["bars"][15]["time"] = t(14*300)
        with self.assertRaises(ValueError):
            m.volatility(d)

    def test_reject_nonfinite_numbers_and_naive_time(self):
        for d in (dict(example("11"), quantity=True), dict(example("11"), end_price=math.inf),
                  dict(example("11"), end_at="2026-01-15T13:00:10")):
            with self.assertRaises(ValueError):
                m.execution(d)
