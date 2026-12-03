"""AI layer: stream reassembly, the ASK tool loop, privacy gates, budget, document rendering (no network)."""

from _isolation import TMP as _TMP  # noqa: F401
import _isolation  # noqa: E402  (ai_consent)

import hashlib
import json
import unittest
from unittest import mock

from personalbb_worker import ai, aidocs, ql, store


def sse(*events) -> list[bytes]:
    out = []
    for ev in events:
        out += [f"event: {ev['type']}\n".encode(), f"data: {json.dumps(ev)}\n".encode(), b"\n"]
    return out


class FakeResp(list):
    def close(self):
        pass


def text_turn(text: str, usage=None) -> FakeResp:
    return FakeResp(sse(
        {"type": "message_start", "message": {"model": "claude-opus-5-5", "usage": usage or {"input_tokens": 1000, "cache_read_input_tokens": 0}}},
        {"type": "content_block_start", "index": 0, "content_block": {"type": "thinking", "thinking": ""}},
        {"type": "content_block_delta", "index": 0, "delta": {"type": "thinking_delta", "thinking": "Vou responder."}},
        {"type": "content_block_delta", "index": 0, "delta": {"type": "signature_delta", "signature": "sig1"}},
        {"type": "content_block_stop", "index": 0},
        {"type": "content_block_start", "index": 1, "content_block": {"type": "text", "text": ""}},
        {"type": "content_block_delta", "index": 1, "delta": {"type": "text_delta", "text": text[:5]}},
        {"type": "content_block_delta", "index": 1, "delta": {"type": "text_delta", "text": text[5:]}},
        {"type": "content_block_stop", "index": 1},
        {"type": "message_delta", "delta": {"stop_reason": "end_turn"}, "usage": {"output_tokens": 200}},
        {"type": "message_stop"}))


def tool_turn(calls: list[tuple[str, str, dict]]) -> FakeResp:
    evs = [{"type": "message_start", "message": {"model": "claude-opus-5-5", "usage": {"input_tokens": 2000}}}]
    for i, (tid, name, inp) in enumerate(calls):
        raw = json.dumps(inp)
        evs += [{"type": "content_block_start", "index": i, "content_block": {"type": "tool_use", "id": tid, "name": name, "input": {}}},
                {"type": "content_block_delta", "index": i, "delta": {"type": "input_json_delta", "partial_json": raw[:7]}},
                {"type": "content_block_delta", "index": i, "delta": {"type": "input_json_delta", "partial_json": raw[7:]}},
                {"type": "content_block_stop", "index": i}]
    evs += [{"type": "message_delta", "delta": {"stop_reason": "tool_use"}, "usage": {"output_tokens": 50}}]
    return FakeResp(sse(*evs))


class AiTest(unittest.TestCase):
    def setUp(self):
        _isolation.ai_consent()  # AF-5.0: scripted model calls need the user's consent (the gate stays on)
        ai._db().execute("DELETE FROM ai_usage")
        ai._db().commit()
        store.kv_set("ai:settings", json.dumps({}))
        self.key = mock.patch.object(ai.secrets, "get", side_effect=lambda n: "test-key" if n == ai.KEY_NAME else None)
        self.key.start()

    def tearDown(self):
        self.key.stop()

    def test_privacy_gates(self):
        self.assertIsNotNone(ai.route_allowed("/api/ledger", {}, False))
        self.assertIsNone(ai.route_allowed("/api/ledger", {}, True))
        self.assertIsNotNone(ai.route_allowed("/api/connectors", {}, True))  # never, even with permission
        self.assertIsNotNone(ai.route_allowed("/api/ai/status", {}, True))
        self.assertIsNotNone(ai.route_allowed("/api/portopt", {}, False))  # defaults to the ledger
        self.assertIsNone(ai.route_allowed("/api/portopt", {"tickers": "PETR4,VALE3"}, False))
        self.assertIsNotNone(ai.route_allowed("/api/btst", {"tickers": "PETR4", "method": "CURRENT"}, False))
        self.assertIsNone(ai.route_allowed("/api/fin/PETR4", {}, False))
        with self.assertRaises(PermissionError):
            ai.api_get("/api/ledger", False)
        with self.assertRaises(ValueError):
            ai.api_get("https://evil.example/api/x", True)

    def test_ql_deny_tables(self):
        store.db().execute("CREATE TABLE IF NOT EXISTS ledger_txn_probe (x)")
        out = ql.run("SELECT 1 AS one", deny_tables={"ledger_txn"})
        self.assertEqual(out["rows"], [[1]])
        with self.assertRaises(PermissionError):  # refused by ai_exposure's table class, with the reason
            ai.run_sql("SELECT * FROM ledger_txn", 10, False)

    def test_compact_keeps_head_and_tail(self):
        big = {"bars": [{"d": i, "c": i * 1.5, "pad": "x" * 50} for i in range(5000)], "source": "brapi"}
        out = ai.compact(big)
        self.assertLessEqual(len(out), ai.TOOL_RESULT_CHARS + 20)
        self.assertIn("itens omitidos", out)
        self.assertIn('"source":"brapi"', out)

    def test_cost_and_budget(self):
        c = ai.cost_of("claude-opus-5-5", {"input_tokens": 1_000_000, "output_tokens": 100_000, "cache_read_input_tokens": 1_000_000,
                                           "cache_creation_input_tokens": 0})
        self.assertAlmostEqual(c, 4.0 + 2.0 + 0.2)
        ai.record("test", "claude-opus-5-5", {"input_tokens": 2_000_000})  # US$ 8 > default budget 5
        with self.assertRaises(ValueError):
            ai._check_budget()

    def test_echo_after_fallback(self):
        content = [{"type": "thinking", "thinking": "", "signature": "a"}, {"type": "text", "text": "parcial"},
                   {"type": "tool_use", "id": "t1", "name": "api_get", "input": {}},
                   {"type": "fallback", "from": {"model": "claude-opus-5-5"}, "to": {"model": "claude-opus-5"}},
                   {"type": "text", "text": "continuação", "_x": 1}]
        self.assertEqual(ai.echo_content(content), [{"type": "text", "text": "parcial"}, {"type": "text", "text": "continuação"}])

    def test_ask_runs_tools_and_streams(self):
        turns = [tool_turn([("t1", "api_get", {"path": "/api/ledger"}), ("t2", "suggest_command", {"command": "PETR4 FIN A", "why": "ver DRE"}),
                            ("t3", "run_sql", {"sql": "SELECT 1 AS one"})]),
                 text_turn("PETR4 lucrou X (fonte: CVM, 2025).")]
        sent = []

        def fake_open(url, source, headers=None, json_body=None, timeout=600):
            sent.append((headers, json.loads(json.dumps(json_body))))  # serialised at send time, like the real call
            return turns.pop(0)

        with mock.patch.object(ai, "open_stream", side_effect=fake_open), mock.patch.object(ai, "_catalogue", return_value="- /api/fin/{ticker}"):
            st = ai.ask({"text": "Como foi o lucro da PETR4?", "ctx": {"security": "PETR4"}, "functions": [{"name": "FIN", "title": "Demonstrações"}]})
            events = list(st.events)
        kinds = [e["type"] for e in events]
        self.assertEqual(kinds[0], "conv")
        self.assertIn("suggest", kinds)
        self.assertEqual(kinds[-1], "done")
        results = {e["name"]: e for e in events if e["type"] == "tool_result"}
        self.assertFalse(results["api_get"]["ok"])            # ledger blocked by default
        self.assertTrue(results["run_sql"]["ok"])
        self.assertEqual("".join(e["delta"] for e in events if e["type"] == "text"), "PETR4 lucrou X (fonte: CVM, 2025).")
        # Request shape: adaptive thinking, effort, fallback beta, cached system prompt, no forced tool choice.
        h, body = sent[0]
        self.assertEqual(body["thinking"]["type"], "adaptive")
        self.assertEqual(body["output_config"]["effort"], "medium")
        self.assertEqual(body["fallbacks"], "default")
        self.assertIn("server-side-fallback-2026-07-01", h["anthropic-beta"])
        self.assertEqual(h["anthropic-version"], ai.VERSION)
        self.assertNotIn("tool_choice", body)
        self.assertIn("cache_control", body["system"][0])
        self.assertTrue(body["stream"])
        # Second request carries the tool results in one user message, after the assistant's tool calls.
        msgs = sent[1][1]["messages"]
        self.assertEqual(msgs[-2]["role"], "assistant")
        self.assertEqual([b["type"] for b in msgs[-1]["content"]], ["tool_result"] * 3)
        self.assertTrue(msgs[-1]["content"][0]["is_error"])
        # Conversation persisted with thinking signature intact; usage recorded.
        conv = ai._load_conv(events[-1]["id"])
        last = conv["messages"][-1]["content"]
        self.assertEqual(last[0]["signature"], "sig1")
        self.assertGreater(events[-1]["cost"], 0)
        self.assertEqual(ai.conversation({}, events[-1]["id"])["transcript"][-1]["suggest"][0]["command"], "PETR4 FIN A")

    def test_deleted_conversation_is_not_saved_again(self):
        # An answer still streaming when its conversation is deleted saves in its finally block: no resurrection.
        c = ai._load_conv(None)
        ai._save_conv(c, {})
        self.assertTrue(any(r["id"] == c["id"] for r in ai.conversations()["items"]))
        ai.delete_conversation({}, c["id"])
        ai._save_conv(c, {})
        self.assertFalse(any(r["id"] == c["id"] for r in ai.conversations()["items"]))

    def test_ask_modes_map_to_settings(self):
        s = ai.settings()
        self.assertEqual(ai.ask_mode(None, s), {"id": "normal", "model": "claude-opus-5-5", "label": "Claude Opus 5.5", "effort": "medium"})
        fast = ai.ask_mode("fast", s)
        self.assertEqual((fast["model"], fast["effort"]), (ai.cheapest_model(), "low"))
        self.assertEqual(fast["model"], "claude-haiku-5-5")
        self.assertEqual(ai.ask_mode("deep", s)["effort"], "high")          # medium → high
        s["effort"]["ask"] = "high"
        self.assertEqual(ai.ask_mode("deep", s)["effort"], "xhigh")         # one step up
        s["effort"]["ask"] = "max"
        self.assertEqual(ai.ask_mode("deep", s)["effort"], "max")           # already at the top
        s["effort"]["ask"] = "low"
        self.assertEqual(ai.ask_mode("deep", s)["effort"], "high")          # at least high
        with self.assertRaises(ValueError):
            ai.ask_mode("voice", s)
        self.assertEqual([m["id"] for m in ai.status()["ask_modes"]], ["normal", "fast", "deep"])

    def test_ask_fast_mode_uses_cheapest_model(self):
        sent = []

        def fake_open(url, source, headers=None, json_body=None, timeout=600):
            sent.append(json.loads(json.dumps(json_body)))
            return text_turn("Resposta curta.")

        with mock.patch.object(ai, "open_stream", side_effect=fake_open), mock.patch.object(ai, "_catalogue", return_value=""):
            events = list(ai.ask({"text": "Qual a Selic?", "mode": "fast"}).events)
            cid = events[-1]["id"]
            events2 = list(ai.ask({"conv_id": cid, "text": "E o IPCA?", "mode": "deep"}).events)
        self.assertEqual(sent[0]["model"], "claude-haiku-5-5")
        self.assertEqual(sent[0]["output_config"]["effort"], "low")
        self.assertNotIn("fallbacks", sent[0])                              # no server-side fallback for Haiku
        self.assertEqual(sent[0]["thinking"]["display"], "summarized")      # "updates" is not offered on Haiku
        self.assertEqual(events[0]["mode"], "fast")
        self.assertEqual(sent[1]["model"], "claude-opus-5-5")
        self.assertEqual(sent[1]["output_config"]["effort"], "high")
        self.assertEqual(events2[0]["model"], "claude-opus-5-5")
        # Earlier turns go back unchanged (thinking included) after the model switch: history is append-only.
        self.assertEqual(sent[1]["messages"][1]["content"][0]["signature"], "sig1")
        tr = ai.conversation({}, cid)["transcript"]
        self.assertEqual([(x.get("mode"), x.get("model")) for x in tr if x["role"] == "assistant"],
                         [("fast", "claude-haiku-5-5"), ("deep", "claude-opus-5-5")])
        with self.assertRaises(ValueError):
            ai.ask({"text": "x", "mode": "image"})

    def test_invalid_tool_json_goes_back_as_error(self):
        acc = ai._Acc()
        acc.event({"type": "content_block_start", "index": 0, "content_block": {"type": "tool_use", "id": "x", "name": "api_get", "input": {}}})
        acc.event({"type": "content_block_delta", "index": 0, "delta": {"type": "input_json_delta", "partial_json": '{"path": "/api/fi'}})
        acc.event({"type": "content_block_stop", "index": 0})
        block = acc.message()["content"][0]
        res, ev = ai._exec_tool(block, ai.settings())
        self.assertTrue(res["is_error"])
        self.assertIn("INVALID_JSON", res["content"])

    def test_no_key(self):
        self.key.stop()
        with mock.patch.object(ai.secrets, "get", return_value=None):
            with self.assertRaises(ValueError):
                ai.ask({"text": "oi"})
        self.key.start()


class AiDocsTest(unittest.TestCase):
    def test_render_page_citations(self):
        msg = {"content": [{"type": "text", "text": "Receita subiu 10%", "citations": [
            {"type": "page_location", "cited_text": "Receita líquida…", "start_page_number": 4, "end_page_number": 5}]},
            {"type": "text", "text": " e a dívida caiu."}]}
        out = aidocs.render(msg)
        self.assertEqual(out["markdown"], "Receita subiu 10% [p. 4] e a dívida caiu.")
        self.assertEqual(out["citations"][0]["page"], 4)

    def test_html_text_and_pdf_pages(self):
        t = aidocs.html_text(b"<html><head><title>x</title><script>bad()</script></head><body><p>Lucro</p><table><tr><td>A</td><td>1</td></tr></table></body></html>")
        self.assertIn("Lucro", t)
        self.assertNotIn("bad()", t)
        self.assertEqual(aidocs.pdf_pages(b"%PDF /Type /Pages /Type /Page /Type/Page"), 2)

    def test_doc_guards(self):
        with self.assertRaises(ValueError):
            aidocs._doc("../x", "pdf", None)
        with self.assertRaises(LookupError):  # a hash no test stores (test_cachegc writes 000…0.pdf in the shared dir)
            aidocs._doc(hashlib.sha256(b"test_doc_guards: never stored").hexdigest(), "pdf", None)

    def test_nl_sql_flags_invalid(self):
        fake = {"content": [{"type": "text", "text": json.dumps({"sql": "DELETE FROM price_bar", "explanation": "x"})}], "_cost": 0.001,
                "model": "claude-opus-5-5"}
        with mock.patch.object(ai, "call", return_value=fake) as c:
            out = aidocs.nl_sql({"question": "apague tudo"})
        self.assertIsNotNone(out["invalid"])
        req = c.call_args[0][1]
        self.assertEqual(req["output_config"]["format"]["type"], "json_schema")
        self.assertNotIn("ledger_txn(", req["system"][0]["text"])


if __name__ == "__main__":
    unittest.main()
