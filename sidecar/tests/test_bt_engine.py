import _isolation  # must precede every personalbb_worker import

import json
import unittest
from datetime import date, timedelta
from unittest.mock import Mock, patch

from personalbb_worker import admission, bt_engine as bt, config, store


def history(closes, *, opens=None, highs=None, lows=None, offset=0):
    start = date(2024, 1, 1) + timedelta(days=offset)
    if opens is None:
        opens = closes
    if highs is None:
        highs = [max(a, b) for a, b in zip(opens, closes)]
    if lows is None:
        lows = [min(a, b) for a, b in zip(opens, closes)]
    rows = [{"date": (start + timedelta(days=i)).isoformat(), "open": o, "high": h,
             "low": l, "close": c, "volume": 100 + i}
            for i, (o, h, l, c) in enumerate(zip(opens, highs, lows, closes))]
    return bt.PriceHistory(rows, "synthetic test prices")


def request(*rules, **settings):
    return {"ticker": "TEST3", "rules": list(rules),
            "settings": {"cost_bps": 0, "slip_bps": 0, **settings}}


class BacktestTests(unittest.TestCase):
    def test_routes_and_preset_overlays(self):
        self.assertEqual([route for route, _ in bt.ROUTES_GET], [r"^/api/bt/presets$", r"^/api/bt/strategies$"])
        self.assertEqual([route for route, _ in bt.ROUTES_POST],
                         [r"^/api/bt/run$", r"^/api/bt/optimize$", r"^/api/bt/strategies$"])
        presets = bt.h_presets({})["presets"]
        self.assertGreaterEqual(len(presets), 8)
        self.assertEqual(len({p["id"] for p in presets}), len(presets))
        preset = next(p for p in presets if p["id"] == "sma_lagged")
        self.assertTrue(preset["name_pt"] and preset["description_pt"])
        out = bt.h_run({**preset, "ticker": "DEMO3"})
        self.assertTrue(out["fixture"])
        self.assertGreaterEqual(out["period"]["bars"], 500)
        self.assertEqual([o["label"] for o in out["overlays"]], ["SMAVG (50)", "MA Lagged"])
        self.assertEqual(out["sub_panels"][0]["label"], "ROC of MA")
        ma, lag = [o["values"] for o in out["overlays"]]
        self.assertEqual(lag[5:], ma[:-5])
        self.assertTrue(all(row["high"] >= max(row["open"], row["close"]) >= row["low"] for row in out["bars"]))
        json.dumps(out, allow_nan=False)

    def test_exec_uses_previous_close_and_prefix_is_invariant(self):
        rule = {"kind": "price_vs_ma", "period": 2}
        original = history([100, 110, 90, 95, 105], opens=[100, 103, 102, 110, 102])
        mutated = history([100, 110, 90, 500, 700], opens=[100, 103, 102, 93, 500])
        for when, fill in (("OPEN", 102), ("CLOSE", 90)):
            with self.subTest(when=when):
                body = request(rule, exec=when)
                with patch.object(bt, "_load_daily", return_value=original):
                    a = bt.h_run(body)
                with patch.object(bt, "_load_daily", return_value=mutated):
                    b = bt.h_run(body)
                first = a["trade_markers"][0]
                self.assertEqual((first["date"], first["price"], first["action"]), ("2024-01-03", fill, "ENTRY"))
                self.assertEqual(first, b["trade_markers"][0])
                self.assertEqual(a["pnl_curve"]["pnl"][:3], b["pnl_curve"]["pnl"][:3])
                self.assertEqual(a["overlays"][0]["values"][:3], b["overlays"][0]["values"][:3])

    def test_adjusted_data_and_weekly_aggregation(self):
        sample = history([100, 110, 120, 130, 140, 150, 160, 170, 180])
        for bar in sample.bars:
            bar["adj_close"] = bar["close"] / 2
        fake = {"bars": sample.bars, "sources": ["test vendor"], "ingested_at": "2024-01-10T12:00:00Z"}
        with patch("personalbb_worker.app.h_prices", return_value=fake) as prices:
            out = bt.h_run({"ticker": "TEST3", "freq": "WEEKLY", "rules": []})
        prices.assert_called_once_with({}, "TEST3")
        self.assertEqual(out["bars"][0], {"date": "2024-01-07", "open": 50, "close": 80,
                                         "high": 80, "low": 50, "volume": 721})
        self.assertEqual(out["source"], "test vendor")
        self.assertEqual(out["ingested_at"], fake["ingested_at"])
        self.assertEqual(out["trade_markers"][0]["price"], 85)
        self.assertEqual(out["period"]["freq"], "WEEKLY")

    def test_long_short_and_total_accounting(self):
        bars = history([100, 110, 120, 100, 90, 110, 120], opens=[100, 100, 110, 120, 120, 90, 90])
        with patch.object(bt, "_load_daily", return_value=bars):
            out = bt.h_run(request({"kind": "price_vs_ma", "period": 2}, side="LS", sizing="FIXED", size_value=1000))
        ledger = out["trades"]
        self.assertEqual([(t["side"], t["open"]) for t in ledger], [("LONG", False), ("SHORT", False), ("LONG", True)])
        self.assertIsNone(ledger[-1]["exit_date"])
        long_pnl, short_pnl, open_pnl = 1000 / 110 * 10, 1000 / 120 * 30, 1000 / 90 * 30
        summary = out["stats"]["summary"]
        additional = out["stats"]["additional"]
        self.assertEqual(summary["trades"], {"long": 1, "short": 1, "total": 2})
        self.assertEqual(summary["wins"], summary["trades"])
        self.assertEqual(summary["losses"], {"long": 0, "short": 0, "total": 0})
        self.assertAlmostEqual(summary["pnl"]["long"], long_pnl + open_pnl)
        self.assertAlmostEqual(summary["pnl"]["short"], short_pnl)
        self.assertAlmostEqual(summary["pnl"]["total"], long_pnl + short_pnl + open_pnl)
        self.assertAlmostEqual(additional["avg_pnl"]["total"], (long_pnl + short_pnl) / 2)
        self.assertAlmostEqual(out["pnl_curve"]["pnl"][-1], sum(t["net_pnl"] for t in ledger))
        for group in (summary, additional):
            self.assertTrue(all(set(metric) == {"long", "short", "total"} for metric in group.values()))

    def test_costs_borrow_and_sizing(self):
        sample = history([100, 100, 90, 90, 90])
        with patch.object(bt, "_load_daily", return_value=sample):
            out = bt.h_run(request({"kind": "price_vs_ma", "period": 3}, side="SHORT",
                                   sizing="FIXED", size_value=900, cost_bps=10, slip_bps=10, borrow_pa=25.2,
                                   max_hold_bars=2))
        trade = out["trades"][0]
        self.assertEqual((trade["qty"], trade["reason"], trade["gross_pnl"]), (10, "max_hold", 0))
        self.assertAlmostEqual(trade["costs"], 4.5)  # 1.8 each fill plus 0.9 borrow between bars
        self.assertAlmostEqual(out["stats"]["summary"]["pnl"]["short"], -4.5)
        self.assertAlmostEqual(out["stats"]["additional"]["total_costs"]["total"], 4.5)

    def test_drawdown_recovery_date_and_duration(self):
        sample = history([100, 100, 80, 90, 100, 110])
        with patch.object(bt, "_load_daily", return_value=sample):
            out = bt.h_run(request())
        stats = out["stats"]["additional"]
        self.assertAlmostEqual(stats["max_dd_pct"]["total"], 20)
        self.assertEqual(stats["max_dd_length"]["total"], 1)
        self.assertEqual(stats["recover_from_max_dd"]["total"], "2024-01-05")
        self.assertEqual(stats["max_dd_recover_period"]["total"], 2)

    def test_protective_orders_intrabar_priority_and_gaps(self):
        for name, rows, fill in (
            ("stop_loss", history([100, 100, 100], lows=[100, 100, 94]), 95),
            ("take_profit", history([100, 100, 100], highs=[100, 100, 106]), 105),
            ("stop_loss", history([100, 100, 100], lows=[100, 100, 94], highs=[100, 100, 106]), 95),
            ("stop_loss", history([100, 100, 91], opens=[100, 100, 90]), 90),
        ):
            with self.subTest(name=name, fill=fill), patch.object(bt, "_load_daily", return_value=rows):
                trade = bt.h_run(request(stop_loss_pct=5, take_profit_pct=5))["trades"][0]
                self.assertEqual(trade["reason"], name)
                self.assertAlmostEqual(trade["exit_price"], fill)
                self.assertAlmostEqual(trade["pct_pnl"], fill - 100)

    def test_close_entry_and_trailing_stop_do_not_use_future_prices(self):
        sample = history([100, 100, 108, 105], highs=[100, 110, 110, 109], lows=[100, 75, 99, 100])
        with patch.object(bt, "_load_daily", return_value=sample):
            trade = bt.h_run(request(exec="CLOSE", trailing_stop_pct=5))["trades"][0]
        self.assertEqual(trade["exit_date"], "2024-01-04")
        self.assertEqual(trade["reason"], "trailing_stop")
        self.assertAlmostEqual(trade["exit_price"], 104.5)
        self.assertAlmostEqual(trade["mae_pct"], -1)

    def test_and_or_and_warmup_from_before_start(self):
        sample = history([100, 100, 120, 125, 130, 135])
        rules = [{"kind": "roc", "period": 1}, {"kind": "roc", "period": 5}]
        body = {**request(*rules), "start": "2024-01-04"}
        with patch.object(bt, "_load_daily", return_value=sample):
            and_result = bt.h_run({**body, "logic": "AND"})
            or_result = bt.h_run({**body, "logic": "OR"})
        self.assertEqual(and_result["trades"], [])
        self.assertEqual(or_result["trades"][0]["entry_date"], "2024-01-04")
        self.assertEqual(or_result["trades"][0]["entry_price"], 125)

    def test_volatility_target_uses_only_prior_returns(self):
        closes = [100 + i / 2 + (i % 2) for i in range(27)]
        sample = history(closes)
        sample.bars[21]["close"] *= 10  # entry bar close must not contribute to the sizing forecast
        vol = bt.techind.stdev([None] + [b / a - 1 for a, b in zip(closes, closes[1:])], 20)[20]
        with patch.object(bt, "_load_daily", return_value=sample):
            out = bt.h_run(request(sizing="VOL_TARGET", vol_target_pct=5, size_value=100))
        trade = out["trades"][0]
        self.assertEqual(trade["entry_date"], "2024-01-22")
        self.assertAlmostEqual(trade["entry_price"] * trade["qty"], 100_000 * min(1, 0.05 / (vol * 252**0.5)))

    def test_benchmark_alignment_and_graceful_skip(self):
        primary = history([100, 102, 102, 103, 104])
        alternate = history([200, 220, 230], offset=1)
        alternate.bars.pop(1)
        feeds = {"TEST3": primary, "ALT": alternate}

        def load(ticker):
            if ticker not in feeds:
                raise ValueError("missing ticker")
            return feeds[ticker]

        with patch.object(bt, "_load_daily", side_effect=load):
            out = bt.h_run({**request(), "benchmarks": ["ALT", "MISSING", "BH", "ALT"]})
        hold, other = out["pnl_curve"]["benchmarks"]
        self.assertEqual((hold["id"], other["id"]), ("BH", "ALT"))
        self.assertEqual(other["pct"][:3], [None, 0, 0])
        self.assertAlmostEqual(other["pct"][3], 15)
        self.assertAlmostEqual(other["pct"][4], 15)
        self.assertAlmostEqual(hold["total_return_pct"], 4)
        for key in ("sharpe", "max_dd_pct", "beta", "alpha_pct", "info_ratio", "cagr_pct"):
            self.assertIsInstance(other[key], float)
        self.assertTrue(any("MISSING" in note for note in out["notes"]))

    def test_all_factors_and_hmm_warmup(self):
        bars = history([100 + i * .1 + (i % 15) for i in range(510)])
        all_rules = [{"kind": kind} for kind in bt.RULE_DEFAULTS]
        with patch.object(bt, "_load_daily", return_value=bars), patch.object(bt.rulebt, "hmm_states",
                side_effect=lambda r, k, mode, first, dates: ([None] * first + ["alta"] * (len(r) - first), [])) as hmm:
            backtest = bt.Backtest(request(*all_rules))
            for rule in backtest.rules:
                with self.subTest(rule=rule["kind"]):
                    directions, overlays, _ = backtest.factor(rule)
                    self.assertEqual(len(directions), len(bars.bars))
                    self.assertTrue(set(directions) <= {None, -1, 0, 1, 2})
                    self.assertTrue(all(len(values) == len(directions) for _, _, values in overlays))
            self.assertEqual(hmm.call_args.args[2:4], ("EXPANDING", 499))
        shorter = history([100 + i for i in range(70)])
        with patch.object(bt, "_load_daily", return_value=shorter):
            out = bt.h_run(request({"kind": "regime_hmm"}))
        self.assertTrue(any("500 bars" in note for note in out["notes"]))

    def test_optimizer_frontier_and_block_bootstrap(self):
        sample = history([100 + i * 0.08 + (i % 18) * (1 if (i // 18) % 2 else -1) for i in range(320)])
        body = {**request({"kind": "sma_cross", "fast": 8, "slow": 25}, side="LS"),
                "objective": "total_return_pct", "max_trials": 250, "mc_scenarios": 1001, "seed": 17}
        with patch.object(bt, "_load_daily", return_value=sample):
            out = bt.h_optimize(body)
        points = out["points"]
        self.assertEqual(out["trials_run"], 250)
        self.assertEqual(len({json.dumps(p["rules"], sort_keys=True) for p in points}), len(points))
        self.assertEqual(out["best"]["total_return_pct"], max(p["total_return_pct"] for p in points))
        self.assertEqual(out["benchmarks"][0]["id"], "BH")
        for p in points:
            a = p["total_return_pct"], p["sharpe"], -p["max_dd_pct"]
            dominates = any(b != a and all(y >= x for x, y in zip(a, b)) for b in
                            ((q["total_return_pct"], q["sharpe"], -q["max_dd_pct"]) for q in points))
            self.assertEqual(p["pareto"], not dominates)
        mc = out["monte_carlo"]
        self.assertEqual((mc["scenarios"], mc["block"], mc["seed"]), (1001, 21, 17))
        self.assertEqual(out["mc_scenarios"], 1001)
        self.assertEqual(mc["fan"]["p50"][0], 0)
        self.assertEqual(mc["fan"]["p50"][-1], mc["final_return_pct"]["p50"])
        for histogram in (mc["hist_return"], mc["hist_mdd"]):
            self.assertEqual(sum(histogram["counts"]), 1001)
            self.assertEqual(len(histogram["edges"]), len(histogram["counts"]) + 1)
        json.dumps(out, allow_nan=False)

    def test_resampling_is_seeded_and_checks_cancellation(self):
        kwargs = {"returns": [0, 0.01, -0.005] * 12, "bh_returns": [0, 0.001, -0.002] * 12,
                  "years": 1, "scenarios": 1000, "seed": 42}
        token = Mock()
        a = bt._monte_carlo(**kwargs, token=token)
        self.assertGreater(token.check.call_count, 1)
        self.assertEqual(a, bt._monte_carlo(**kwargs, token=admission.current_token()))
        token.check.side_effect = admission.Cancelled
        with self.assertRaises(admission.Cancelled):
            bt._monte_carlo(**kwargs, token=token)

    def test_fixture_mode_has_independent_offline_benchmark(self):
        with patch.object(config, "MODE", "fixtures"):
            out = bt.h_run({**request({"kind": "bench_rel", "period": 20}), "benchmarks": ["SPY.US"]})
        hold, benchmark = out["pnl_curve"]["benchmarks"]
        self.assertTrue(out["fixture"])
        self.assertEqual(benchmark["id"], "SPY.US")
        self.assertNotEqual(benchmark["pct"], hold["pct"])

    def test_saved_strategy_crud(self):
        old = store.kv_get(bt.SAVED_KEY)
        try:
            store.kv_set(bt.SAVED_KEY, "[]")
            self.assertEqual(bt.h_strategies({}), {"items": []})
            create = bt.h_strategies_post({"action": "save", "strategy": {"name": "Example", "rules": []}})
            self.assertTrue(create["ok"])
            item = create["items"][0]
            replacement = {**item, "name": "Revised"}
            bt.h_strategies_post({"action": "save", "strategy": replacement})
            self.assertEqual(bt.h_strategies({})["items"], [replacement])
            self.assertEqual(json.loads(store.kv_get(bt.SAVED_KEY)), [replacement])
            self.assertEqual(bt.h_strategies_post({"action": "delete", "id": item["id"]})["items"], [])
            self.assertEqual(bt.h_strategies({})["items"], [])
        finally:
            if old is None:
                conn = store.db()
                conn.execute("DELETE FROM kv WHERE k=?", (bt.SAVED_KEY,))
                conn.commit()
            else:
                store.kv_set(bt.SAVED_KEY, old)


if __name__ == "__main__":
    unittest.main()
