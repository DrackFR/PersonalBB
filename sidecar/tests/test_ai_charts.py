"""ASK structured output (OB-5.3, OB-5.1): show_chart / show_table validation, sources that open as panels, the
chart / table / followups events and their replay from the conversation store (no network: the model is scripted)."""

from _isolation import TMP as _TMP, ai_consent  # noqa: F401  (must come before personalbb_worker)

import json
import unittest
from unittest import mock

from personalbb_worker import ai, store

from test_ai_cite import FakeResp, sse, text_turn, tool_turn

BARS = [{"date": f"2026-10-{d:02d}", "close": 30.0 + d / 10, "volume": 1000 + d} for d in range(1, 11)]


def text_and_tools(text: str, calls: list[tuple[str, str, dict]]) -> FakeResp:
    """One response with a text block followed by tool calls (stop_reason tool_use)."""
    evs = [{"type": "message_start", "message": {"model": "claude-opus-5-5", "usage": {"input_tokens": 500}}},
           {"type": "content_block_start", "index": 0, "content_block": {"type": "text", "text": ""}},
           {"type": "content_block_delta", "index": 0, "delta": {"type": "text_delta", "text": text}},
           {"type": "content_block_stop", "index": 0}]
    for i, (tid, name, inp) in enumerate(calls, 1):
        evs += [{"type": "content_block_start", "index": i, "content_block": {"type": "tool_use", "id": tid, "name": name, "input": {}}},
                {"type": "content_block_delta", "index": i, "delta": {"type": "input_json_delta", "partial_json": json.dumps(inp)}},
                {"type": "content_block_stop", "index": i}]
    evs += [{"type": "message_delta", "delta": {"stop_reason": "tool_use"}, "usage": {"output_tokens": 40}}]
    return FakeResp(sse(*evs))


def chart_input(**kw):
    base = {"type": "line", "title": "PETR4 — fechamento", "units": "R$", "x_key": "date", "y_keys": ["close"],
            "data": [{"date": b["date"], "close": b["close"], "volume": b["volume"]} for b in BARS], "source": "T1"}
    return {**base, **kw}


class ValidateTest(unittest.TestCase):
    KNOWN = [{"n": 1, "route": "/api/prices/PETR4?years=1"}, {"n": 2, "route": "/api/ledger"},
             {"n": 3, "route": "/api/ai/status"}]

    def test_chart_ok_and_trimmed(self):
        out = ai.clean_chart({**chart_input(), "bogus": 1, "title": "<b>x</b>\x07" + "y" * 300}, self.KNOWN)
        self.assertEqual(out["chart_type"], "line")
        self.assertEqual(out["y_keys"], ["close"])
        self.assertNotIn("bogus", out)
        self.assertEqual(set(out["data"][0]), {"date", "close"})          # unknown row keys dropped
        self.assertTrue(out["title"].startswith("<b>x</b>y"))            # kept as text (the UI never renders markup)
        self.assertLessEqual(len(out["title"]), 120)
        self.assertNotIn("\x07", out["title"])
        self.assertEqual(out["source"], {"n": 1, "route": "/api/prices/PETR4?years=1", "command": "PETR4 CHART 1Y", "personal": False})

    def test_chart_rejections(self):
        bad = [
            ({"type": "pie"}, "type"),
            ({"y_keys": ["date"]}, "x_key"),
            ({"y_keys": []}, "y_keys"),
            ({"y_keys": [f"k{i}" for i in range(9)]}, "8 s"),
            ({"data": []}, "data"),
            ({"data": [{"date": "2026-01-01"}]}, "close"),
            ({"data": [{"date": "2026-01-01", "close": float("nan")}]}, "finito"),
            ({"data": [{"date": "2026-01-01", "close": "1,5"}]}, "finito"),
            ({"data": [{"date": "2026-01-01", "close": True}]}, "finito"),
            ({"data": [{"date": {"x": 1}, "close": 1}]}, "date"),
            ({"data": [{"close": 1}]}, "x_key"),
            ({"data": [{"date": "2026-01-01", "close": None}]}, "nenhum valor"),
            ({"type": "scatter", "data": [{"date": "2026-01-01", "close": 1}]}, "scatter"),
            ({"data": [{"date": "d", "close": 1}] * 2001}, "2000"),
            ({"data": [{"date": "2026-01-01", "close": 10 ** 400}]}, "finito"),
        ]
        for patch, word in bad:
            with self.assertRaises(ValueError, msg=patch) as cm:
                ai.clean_chart(chart_input(**patch), self.KNOWN)
            self.assertIn(word, str(cm.exception), patch)

    def test_chart_nulls_and_scatter(self):
        out = ai.clean_chart(chart_input(data=[{"date": "2026-01-01", "close": None}, {"date": "2026-01-02", "close": 2}]))
        self.assertIsNone(out["data"][0]["close"])
        sc = ai.clean_chart({"type": "scatter", "title": "x", "x_key": "beta", "y_keys": ["ret"],
                             "data": [{"beta": 0.8, "ret": 1.2}, {"beta": 1.1, "ret": -3}]})
        self.assertNotIn("source", sc)

    def test_sources(self):
        self.assertIsNone(ai.clean_chart(chart_input(source="T9"), self.KNOWN).get("source"))      # no such call
        self.assertIsNone(ai.clean_chart(chart_input(source="T3"), self.KNOWN).get("source"))      # never-class route
        led = ai.clean_chart(chart_input(source="[T2]"), self.KNOWN)["source"]
        self.assertEqual((led["command"], led["personal"]), ("LEDGER", True))
        by_path = ai.clean_chart(chart_input(source="/api/prices/PETR4?years=1"), self.KNOWN)["source"]
        self.assertEqual(by_path["n"], 1)
        self.assertIsNone(ai.open_spec("/api/does-not-exist"))
        spec = ai.open_spec("/api/news?limit=5")
        self.assertEqual((spec["command"], spec["personal"]), (None, False))   # opens in the ASKV data panel
        self.assertEqual(ai.route_command("/api/series/SGS:432", {}), "SERIES SGS:432")

    def test_table(self):
        out = ai.clean_table({"title": "Pares", "columns": [
            {"key": "tk", "label": "Ticker", "type": "text"}, {"key": "pl", "type": "number", "decimals": 1, "unit": "x"},
            {"key": "r", "type": "percent"}, {"key": "d", "type": "date"}],
            "rows": [{"tk": "PETR4", "pl": 4.2, "r": 12.5, "d": "2026-11-01", "extra": "drop"}, {"tk": "VALE3"}],
            "source": "T1", "html": "<script>"}, self.KNOWN)
        self.assertEqual([c["key"] for c in out["columns"]], ["tk", "pl", "r", "d"])
        self.assertEqual(out["columns"][1], {"key": "pl", "label": "pl", "type": "number", "decimals": 1, "unit": "x"})
        self.assertEqual(out["rows"][1], {"tk": "VALE3", "pl": None, "r": None, "d": None})
        self.assertNotIn("html", out)
        self.assertEqual(out["source"]["n"], 1)
        for patch, word in (({"columns": []}, "columns"), ({"columns": [{"key": "a", "type": "money"}]}, "type"),
                            ({"columns": [{"key": "a", "type": "number", "decimals": 12}]}, "decimals"),
                            ({"columns": [{"key": "a", "type": "text"}, {"key": "a", "type": "text"}]}, "repetida"),
                            ({"rows": [{"a": {"b": 1}}]}, "objeto"), ({"rows": [{"a": float("inf")}], "columns": [{"key": "a", "type": "number"}]}, "finito"),
                            ({"rows": [{"a": 1}] * 501}, "500"), ({"rows": []}, "rows")):
            body = {"title": "t", "columns": [{"key": "a", "type": "text"}], "rows": [{"a": "x"}], **patch}
            with self.assertRaises(ValueError, msg=patch) as cm:
                ai.clean_table(body)
            self.assertIn(word, str(cm.exception))

    def test_followups(self):
        self.assertEqual(ai.clean_followups({"questions": [" E a VALE3? ", "e a vale3?", "", "Qual o P/L?", "x" * 300, "4"]}),
                         ["E a VALE3?", "Qual o P/L?", "x" * 159 + "…"])
        with self.assertRaises(ValueError):
            ai.clean_followups({"questions": ["", 3]})


class StreamTest(unittest.TestCase):
    def setUp(self):
        # The consent gate stays on: record the user's consent in the test database (as POST /api/ai/consent does)
        # so the module also passes run alone, and put the earlier state back in tearDown.
        self._consent = store.kv_get(ai.CONSENT_KEY)
        ai_consent()
        ai._db().execute("DELETE FROM ai_usage")
        ai._db().commit()
        ai.aibudget._db().execute("DELETE FROM ai_reservation")  # no hold left by an earlier module (any run order)
        ai.aibudget._db().commit()
        store.kv_set("ai:settings", json.dumps({}))
        self.key = mock.patch.object(ai.secrets, "get", side_effect=lambda n: "test-key" if n == ai.KEY_NAME else None)
        self.key.start()

    def tearDown(self):
        store.kv_set(ai.CONSENT_KEY, self._consent if self._consent is not None else "null")
        self.key.stop()

    def _run(self, turns, body):
        sent = []

        def fake_open(url, source, headers=None, json_body=None, timeout=600):
            sent.append(json.loads(json.dumps(json_body)))
            return turns.pop(0)  # an extra model call would pop from an empty list and fail the test

        def fake_get(path, allow, **_kw):  # api_get(..., contract=True) since C08
            return {"security": {"ticker": "PETR4"}, "bars": BARS, "source": "brapi", "as_of": "2026-10-10"}

        with mock.patch.object(ai, "open_stream", side_effect=fake_open), mock.patch.object(ai, "_catalogue", return_value="- /api/x"), \
                mock.patch.object(ai, "api_get", side_effect=fake_get):
            events = list(ai.ask(body).events)
        return events, sent

    def test_chart_in_the_same_response_as_its_data_call(self):
        turns = [tool_turn([("a1", "api_get", {"path": "/api/prices/PETR4?years=1"}), ("c1", "show_chart", chart_input())]),
                 text_and_tools("A PETR4 subiu 3% em outubro [T1].",
                                [("f1", "suggest_followups", {"questions": ["E contra o Ibovespa?", "Qual a volatilidade?"]})])]
        events, sent = self._run(turns, {"text": "mostra o fechamento da PETR4"})
        self.assertEqual(len(sent), 2)  # the follow-ups came with the answer: no third call
        tools = [e for e in events if e["type"] == "tool"]
        self.assertEqual([e.get("n") for e in tools], [1, None, None])          # outputs get no citation number
        self.assertNotIn("input", next(e for e in tools if e["name"] == "show_chart"))
        chart = next(e for e in events if e["type"] == "chart")
        self.assertEqual(chart["chart_type"], "line")
        self.assertEqual(chart["source"]["command"], "PETR4 CHART 1Y")
        self.assertEqual(len(chart["data"]), 10)
        self.assertEqual(next(e for e in events if e["type"] == "followups")["questions"], ["E contra o Ibovespa?", "Qual a volatilidade?"])
        # The model hears the chart was shown; the tool results go back in one user message, in call order.
        res = sent[1]["messages"][-1]["content"]
        self.assertEqual([r["tool_use_id"] for r in res], ["a1", "c1"])
        self.assertIn("chart shown to the user (10 rows)", res[1]["content"])
        # History replays them.
        conv = ai.conversation({}, events[0]["id"])
        turn = conv["transcript"][-1]
        self.assertEqual(turn["outputs"][0]["kind"], "chart")
        self.assertEqual(turn["outputs"][0]["source"]["n"], 1)
        self.assertEqual(turn["followups"], ["E contra o Ibovespa?", "Qual a volatilidade?"])
        self.assertEqual([t["name"] for t in turn["tools"]], ["api_get"])  # rows are not stored twice

    def test_rejected_chart_goes_back_to_the_model(self):
        turns = [tool_turn([("c1", "show_chart", chart_input(data=[{"date": "2026-01-01", "close": "alto"}]))]),
                 text_turn("Sem gráfico.")]
        events, sent = self._run(turns, {"text": "gráfico?"})
        self.assertFalse(any(e["type"] == "chart" for e in events))
        res = sent[1]["messages"][-1]["content"][0]
        self.assertTrue(res["is_error"])
        self.assertIn("rejeitado", res["content"])
        ev = next(e for e in events if e["type"] == "tool_result")
        self.assertFalse(ev["ok"])

    def test_output_cap_and_earlier_sources(self):
        first = [tool_turn([("a1", "api_get", {"path": "/api/prices/PETR4"})]), text_turn("ok [T1]")]
        events, _ = self._run(first, {"text": "busca"})
        cid = events[0]["id"]
        calls = [(f"t{i}", "show_table", {"title": f"t{i}", "columns": [{"key": "a", "type": "number"}], "rows": [{"a": i}],
                                          "source": "T1"}) for i in range(ai.MAX_OUTPUTS + 1)]
        events, sent = self._run([tool_turn(calls), text_turn("tabelas")], {"conv_id": cid, "text": "tabelas"})
        tables = [e for e in events if e["type"] == "table"]
        self.assertEqual(len(tables), ai.MAX_OUTPUTS)
        self.assertEqual(tables[0]["source"]["route"], "/api/prices/PETR4")  # a call of an earlier answer
        self.assertTrue(sent[1]["messages"][-1]["content"][-1]["is_error"])


if __name__ == "__main__":
    unittest.main()
