"""HYPO hypothesis tester: spec validation, indicators, statistics, the event engine on synthetic prices (timing, no
look-ahead, non-overlap, split, equity), caching, and the natural-language parse with a mocked AI client (no API call)."""

import _isolation  # noqa: F401  (throwaway state dir before importing the worker)

import json
import math
import random
import unittest
from datetime import date, timedelta
from unittest import mock

from personalbb_worker import ai, hypo, store


def bdays(n, start=date(2015, 1, 5)):
    out, d = [], start
    while len(out) < n:
        if d.weekday() < 5:
            out.append(d.isoformat())
        d += timedelta(days=1)
    return out


def series(ticker, closes, opens=None, dates=None):
    ds = dates or bdays(len(closes))
    return {"ticker": ticker, "dates": ds, "close": list(closes), "open": list(opens) if opens else [None] * len(closes),
            "source": "test", "name": ticker}


def walk(n, seed=3, mu=0.0003, sd=0.015, p0=50.0):
    rng = random.Random(seed)
    p, out = p0, []
    for _ in range(n):
        p *= math.exp(rng.gauss(mu, sd))
        out.append(p)
    return out


class SpecTest(unittest.TestCase):
    def test_defaults_and_canonical_form(self):
        s = hypo.normalize_spec({"subject": "petr4", "conditions": [{"type": "RET", "ticker": "ibov", "op": "<=", "value": "-2"}]})
        self.assertEqual(s["subject"], "PETR4")
        self.assertEqual(s["conditions"], [{"type": "ret", "ticker": "IBOV", "op": "<=", "value": -2.0, "n": 1}])
        self.assertEqual(s["horizons"], [1, 5, 10, 21])
        self.assertTrue(s["non_overlapping"])
        self.assertEqual((s["years"], s["entry"], s["split"], s["side"], s["cost_bps"]), (10, "close", 0.7, "long", 0.0))

    def test_types_and_errors(self):
        s = hypo.normalize_spec({"subject": "VALE3", "horizons": "21, 5,5", "split": "2022-01-03", "conditions": [
            {"type": "ma", "n": 200, "op": ">"}, {"type": "rsi", "op": "<=", "value": 30},
            {"type": "vol", "states": "stress"}, {"type": "regime", "states": ["crash", "baixa"]},
            {"type": "dow", "days": [5, 1.0]}, {"type": "month", "months": ["12"]}]})
        c = s["conditions"]
        self.assertEqual(c[0]["op"], "above")
        self.assertEqual(c[1]["n"], 14)
        self.assertEqual(c[3]["states"], ["baixa", "crash"])
        self.assertEqual(c[4]["days"], [1, 5])
        self.assertEqual(c[5]["months"], [12])
        self.assertEqual(s["horizons"], [5, 21])
        self.assertEqual(s["split"], "2022-01-03")
        bad = [
            {"conditions": [{"type": "ret", "op": "<=", "value": 1}]},                       # no subject
            {"subject": "X", "conditions": []},
            {"subject": "X", "conditions": [{"type": "foo"}]},
            {"subject": "X", "conditions": [{"type": "ret", "op": "=", "value": 1}]},
            {"subject": "X", "conditions": [{"type": "ma", "op": "above"}]},                  # MA needs n
            {"subject": "X", "conditions": [{"type": "rsi", "op": "<=", "value": 130}]},
            {"subject": "X", "conditions": [{"type": "vol", "states": ["high"]}]},
            {"subject": "X", "conditions": [{"type": "dow", "days": [6]}]},
            {"subject": "X", "conditions": [{"type": "ret", "op": "<=", "value": 1}], "horizons": [0]},
            {"subject": "X", "conditions": [{"type": "ret", "op": "<=", "value": 1}], "split": 0.95},
            {"subject": "X;DROP", "conditions": [{"type": "ret", "op": "<=", "value": 1}]},
        ]
        for spec in bad:
            with self.assertRaises(ValueError, msg=json.dumps(spec)):
                hypo.normalize_spec(spec)

    def test_describe(self):
        s = hypo.normalize_spec({"subject": "PETR4", "conditions": [{"type": "ret", "ticker": "IBOV", "op": "<=", "value": -2},
                                                                    {"type": "dow", "days": [1]}]})
        self.assertEqual(hypo.describe_condition(s["conditions"][0], "PETR4"), "IBOV retorno diário <= -2%")
        self.assertEqual(hypo.describe_condition(s["conditions"][1], "PETR4", "en"), "weekday ∈ {Mon}")


class IndicatorTest(unittest.TestCase):
    def test_rsi_wilder(self):
        c = [1, 2, 3, 2, 3, 4, 3, 4, 5, 6, 5, 6, 7, 8, 7, 8, 9]
        r = hypo.rsi(c, 14)
        self.assertIsNone(r[13])
        self.assertAlmostEqual(r[14], 100 - 100 / (1 + 10 / 4))   # 10 up, 4 down moves of 1
        g, l = 10 / 14, 4 / 14
        g, l = (g * 13 + 1) / 14, (l * 13) / 14
        self.assertAlmostEqual(r[15], 100 - 100 / (1 + g / l))
        self.assertEqual(hypo.rsi([1, 2, 3, 4, 5, 6], 3)[5], 100.0)

    def test_returns_gap_sma(self):
        c = [100, 110, 99, 99]
        self.assertEqual(hypo.pct_return(c, 1)[:2], [None, 10.000000000000009])
        self.assertAlmostEqual(hypo.pct_return(c, 2)[2], -1.0)
        self.assertAlmostEqual(hypo.gap([None, 105, 100, None], c)[1], 5.0)
        self.assertIsNone(hypo.gap([None, 105, 100, None], c)[3])
        self.assertEqual(hypo.sma([1, 2, 3, 4], 2), [None, 1.5, 2.5, 3.5])


class StatsTest(unittest.TestCase):
    def test_welch_textbook(self):
        # Welch (1947) style example used on Wikipedia: t = −2.46, ν = 25.0, p = 0.021
        a = [27.5, 21.0, 19.0, 23.6, 17.0, 17.9, 16.9, 20.1, 21.9, 22.6, 23.1, 19.6, 19.0, 21.7, 21.4]
        b = [27.1, 22.0, 20.8, 23.4, 23.4, 23.5, 25.8, 22.0, 24.8, 20.2, 21.9, 22.1, 22.9, 20.5, 24.4]
        w = hypo.welch(a, b)
        self.assertAlmostEqual(w["t"], -2.46, places=2)
        self.assertAlmostEqual(w["df"], 25.0, places=1)
        self.assertAlmostEqual(w["p"], 0.021, places=3)

    def test_one_sample_and_d(self):
        t, p = hypo.t_one([1.0, 2.0, 3.0])
        self.assertAlmostEqual(t, 2 / (1 / math.sqrt(3)))
        self.assertLess(p, 0.1)
        self.assertEqual(hypo.t_one([1.0]), (None, None))
        self.assertAlmostEqual(hypo.cohen_d([1, 2, 3], [2, 3, 4]), -1.0)

    def test_bootstrap_deterministic_and_sensible(self):
        rng = random.Random(1)
        pool = [rng.gauss(0, 1) for _ in range(3000)]
        same = pool[:200]
        shifted = [x + 0.5 for x in pool[1000:1200]]
        a = hypo.bootstrap_p(same, pool)
        self.assertEqual(a, hypo.bootstrap_p(same, pool))   # fixed seed
        self.assertGreater(a["p"], 0.05)
        b = hypo.bootstrap_p(shifted, pool)
        self.assertLess(b["p"], 0.01)
        self.assertEqual(b["b"], hypo.BOOT_MAX)
        self.assertEqual(hypo.boot_count(10_000), hypo.BOOT_MIN)

    def test_non_overlapping(self):
        self.assertEqual(hypo.non_overlapping([1, 2, 3, 6, 7, 12], 5), [1, 6, 12])
        self.assertEqual(hypo.non_overlapping([1, 2, 3], 1), [1, 2, 3])


class EngineTest(unittest.TestCase):
    def setUp(self):
        n = 400
        self.c = [100.0] * n
        # a +1 % day every 20 sessions, then +2 % over the next 5 sessions; flat otherwise
        self.drops = list(range(30, n - 30, 20))
        p = 100.0
        cl = []
        for i in range(n):
            if i in self.drops:
                p *= 0.97
            elif any(0 < i - d <= 5 for d in self.drops):
                p *= 1.02 ** (1 / 5)
            cl.append(p)
        self.c = cl
        self.s = series("AAA", cl)

    def spec(self, **kw):
        base = {"subject": "AAA", "conditions": [{"type": "ret", "op": "<=", "value": -2}], "horizons": [1, 5]}
        return hypo.normalize_spec({**base, **kw})

    def test_events_timing_and_forward_returns(self):
        r = hypo.run(self.spec(), {"AAA": self.s})
        self.assertEqual(r["signal_days"], len(self.drops))
        h1, h5 = r["horizons"]
        self.assertEqual(h5["n"], len(self.drops))
        self.assertAlmostEqual(h5["mean"], 2.0, places=6)      # entry at the close of the drop day: the 5-day rebound
        self.assertAlmostEqual(h1["mean"], (1.02 ** 0.2 - 1) * 100, places=6)
        self.assertEqual(h5["hit"], 1.0)
        self.assertLess(h5["welch_p"], 1e-6)
        self.assertEqual(r["events"][0]["date"], self.s["dates"][self.drops[0]])
        # entry "next": the first rebound day is lost
        r2 = hypo.run(self.spec(entry="next"), {"AAA": self.s})
        self.assertAlmostEqual(r2["horizons"][0]["mean"], (1.02 ** 0.2 - 1) * 100, places=6)
        self.assertAlmostEqual(r2["horizons"][1]["mean"], (1.02 ** 0.8 - 1) * 100, places=6)

    def test_no_look_ahead_in_conditions(self):
        # perturbing prices after day k must not change any signal on or before k
        k = 200
        alt = self.c[:k + 1] + [x * 1.3 for x in self.c[k + 1:]]
        a = hypo.run(self.spec(), {"AAA": self.s})
        b = hypo.run(self.spec(), {"AAA": series("AAA", alt)})
        da = [e["date"] for e in a["events"] if e["date"] <= self.s["dates"][k]]
        db = [e["date"] for e in b["events"] if e["date"] <= self.s["dates"][k]]
        self.assertEqual(da, db)

    def test_non_overlap_and_split(self):
        cl = walk(800)
        s = series("BBB", cl)
        spec = hypo.normalize_spec({"subject": "BBB", "conditions": [{"type": "rsi", "op": "<=", "value": 45}],
                                    "horizons": [10], "split": 0.5})
        r = hypo.run(spec, {"BBB": s})
        h = r["horizons"][0]
        used = [e["date"] for e in r["events"] if e["used"][0]]
        idx = [s["dates"].index(d) for d in used]
        self.assertTrue(all(b - a >= 10 for a, b in zip(idx, idx[1:])))
        self.assertEqual(h["n"], len(used))
        self.assertEqual(h["split"]["is"]["n"] + h["split"]["oos"]["n"], h["n"])
        self.assertTrue(all(d < r["split_date"] for d in used[:h["split"]["is"]["n"]]))
        r2 = hypo.run({**spec, "non_overlapping": False}, {"BBB": s})
        self.assertGreater(r2["horizons"][0]["n"], h["n"])
        self.assertTrue(any("sobrepostos" in c["pt"] for c in r2["caveats"]))

    def test_cross_ticker_exact_dates_and_calendar(self):
        ds = bdays(300)
        a = series("AAA", walk(300, seed=5), dates=ds)
        # the condition security misses every 10th session: those days are not evaluable
        keep = [d for i, d in enumerate(ds) if i % 10]
        bcl = walk(len(keep), seed=6)
        b = series("BBB", bcl, dates=keep)
        spec = hypo.normalize_spec({"subject": "AAA", "conditions": [{"type": "ret", "ticker": "BBB", "op": ">", "value": -100},
                                                                     {"type": "dow", "days": [1, 2, 3, 4, 5]}], "horizons": [1]})
        r = hypo.run(spec, {"AAA": a, "BBB": b})
        self.assertNotIn(ds[10], [e["date"] for e in r["events"]])
        self.assertEqual(r["signal_days"], len(keep) - 1)   # first BBB day has no return
        self.assertTrue(any("mesma data" in c["pt"] for c in r["caveats"]))

    def test_equity_trade_the_signal(self):
        ds = bdays(12)
        cl = [100, 100, 110, 121, 121, 121, 110, 121, 121, 121, 121, 121]
        e = hypo.equity(ds, cl, [1, 2, 5], 2, 0, 0)
        # trades: enter 1 (100) exit 3 (121): +21 %; signal 2 inside the trade is skipped; enter 5 (121) exit 7 (121): 0
        self.assertEqual(e["trades"], 2)
        self.assertAlmostEqual(e["total"], 0.21)
        self.assertAlmostEqual(e["equity"][2], 1.10)
        self.assertAlmostEqual(e["equity"][6], 1.21 * 110 / 121)
        self.assertAlmostEqual(e["bh_total"], 0.21)
        self.assertAlmostEqual(e["win_rate"], 0.5)
        s = hypo.equity(ds, cl, [1], 2, 0, 0, side="short", cost_bps=100)
        self.assertAlmostEqual(s["total"], (1 - 0.21) * 0.99 - 1)

    def test_vol_regime_dow_month_hooks(self):
        s = self.s
        spec = hypo.normalize_spec({"subject": "AAA", "horizons": [1], "conditions": [
            {"type": "vol", "states": ["stress"]}, {"type": "regime", "states": ["baixa"]},
            {"type": "dow", "days": [1, 2, 3, 4, 5]}, {"type": "month", "months": list(range(1, 13))}]})
        vol = {d: ("stress" if i % 2 else "calm") for i, d in enumerate(s["dates"])}
        reg = {d: ("baixa" if i % 3 == 0 else "alta") for i, d in enumerate(s["dates"])}
        r = hypo.run(spec, {"AAA": s}, lambda t: vol, lambda t, k: reg)
        exp = [d for i, d in enumerate(s["dates"]) if i % 2 and i % 3 == 0]
        self.assertEqual(r["signal_days"], len(exp))
        self.assertEqual(r["events"][0]["values"][:2], ["stress", "baixa"])
        self.assertTrue(any("Viterbi" in c["pt"] for c in r["caveats"]))
        with self.assertRaises(ValueError):
            hypo.run(spec, {"AAA": s})   # no vol/regime provider

    def test_gap_needs_opens(self):
        spec = hypo.normalize_spec({"subject": "AAA", "conditions": [{"type": "gap", "op": "<=", "value": -1}]})
        with self.assertRaises(ValueError):
            hypo.run(spec, {"AAA": self.s})


class HandlerTest(unittest.TestCase):
    def test_hypo_for_caches_by_last_bar(self):
        s = series("CCC", walk(600, seed=9))
        spec = {"subject": "CCC", "conditions": [{"type": "ret", "n": 5, "op": "<=", "value": -3}], "horizons": [5]}
        with mock.patch.object(hypo, "load_series", return_value=s) as ls:
            a = hypo.hypo_for(spec)
            b = hypo.hypo_for(spec)
        self.assertFalse(a["cached"])
        self.assertTrue(b["cached"])
        self.assertEqual(a["horizons"][0]["mean"], b["horizons"][0]["mean"])
        self.assertEqual(ls.call_count, 2)
        s2 = {**s, "dates": s["dates"] + [bdays(601)[-1]], "close": s["close"] + [s["close"][-1] * 1.01], "open": s["open"] + [None]}
        with mock.patch.object(hypo, "load_series", return_value=s2):
            self.assertFalse(hypo.hypo_for(spec)["cached"])
        with mock.patch.object(hypo, "load_series", return_value=s):
            out = hypo.h_hypo({"spec": json.dumps(spec)})
        self.assertTrue(out["cached"])
        with self.assertRaises(ValueError):
            hypo.h_hypo({"spec": "{bad"})
        g = hypo.h_grammar({})
        self.assertEqual(hypo.normalize_spec(g["example"])["subject"], "PETR4")


class ParseTest(unittest.TestCase):
    def setUp(self):
        _isolation.ai_consent()  # AF-5.0: scripted model calls need the user's consent (the gate stays on)
        store.kv_set("ai:settings", json.dumps({}))

    def fake(self, payload):
        return {"content": [{"type": "text", "text": json.dumps(payload)}], "_cost": 0.0004, "model": ai.cheapest_model(),
                "stop_reason": "end_turn"}

    def test_parse_builds_spec_with_cheapest_model_low_effort(self):
        out_ai = {"subject": "", "conditions": [
            {"type": "ret", "ticker": "IBOV", "op": "<=", "value": -2, "n": 1, "states": [], "days": [], "months": []},
            {"type": "rsi", "ticker": "", "op": "<=", "value": 30, "n": 0, "states": [], "days": [], "months": []}],
            "horizons": [5, 21], "non_overlapping": True, "years": 0, "entry": "close",
            "explanation": "Li como: Ibovespa cai 2% no dia e IFR14 ≤ 30.", "unsupported": ""}
        with mock.patch.object(ai, "call", return_value=self.fake(out_ai)) as c:
            out = hypo.h_parse({"text": "PETR4 sobe depois que o Ibovespa cai 2% e o IFR está abaixo de 30?", "subject": "petr4"})
        feature, req = c.call_args[0]
        self.assertEqual(feature, "hypo_parse")
        self.assertEqual(req["model"], ai.cheapest_model())
        self.assertEqual(req["output_config"]["effort"], "low")
        self.assertEqual(req["output_config"]["format"]["type"], "json_schema")
        self.assertIn("PETR4", req["messages"][0]["content"])
        self.assertTrue(out["valid"])
        self.assertEqual(out["spec"]["subject"], "PETR4")
        self.assertEqual(out["spec"]["conditions"][1], {"type": "rsi", "ticker": "", "op": "<=", "value": 30.0, "n": 14})
        self.assertEqual(out["spec"]["horizons"], [5, 21])
        self.assertEqual(out["spec"]["years"], 10)

    def test_parse_invalid_spec_is_returned_for_editing(self):
        out_ai = {"subject": "VALE3", "conditions": [{"type": "ma", "ticker": "", "op": "above", "value": 0, "n": 0, "states": [],
                                                      "days": [], "months": []}],
                  "horizons": [], "non_overlapping": True, "years": 10, "entry": "close", "explanation": "", "unsupported": "notícias"}
        with mock.patch.object(ai, "call", return_value=self.fake(out_ai)):
            out = hypo.h_parse({"text": "VALE3 acima da média"})
        self.assertFalse(out["valid"])
        self.assertIn("ma", out["invalid"])
        self.assertEqual(out["unsupported"], "notícias")
        self.assertEqual(out["spec"]["subject"], "VALE3")

    def test_parse_guards(self):
        with self.assertRaises(ValueError):
            hypo.h_parse({"text": "  "})
        with mock.patch.object(ai, "call", return_value={"content": [{"type": "text", "text": "não sei"}], "_cost": 0}):
            with self.assertRaises(ValueError):
                hypo.h_parse({"text": "algo"})

    def test_budget_ceiling_blocks_before_any_request(self):
        store.kv_set("ai:settings", json.dumps({"budget_usd": 0.0}))
        with mock.patch.object(ai.secrets, "get", return_value="test-key"), \
                mock.patch.object(ai, "request_json", side_effect=AssertionError("no network")) as rq:
            with self.assertRaises(ValueError) as e:
                hypo.h_parse({"text": "PETR4 em janeiro"})
        self.assertIn("orçamento", str(e.exception))
        rq.assert_not_called()


if __name__ == "__main__":
    unittest.main()
