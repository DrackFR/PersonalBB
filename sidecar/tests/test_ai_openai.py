"""SEN-3 — OpenAI as the second AI provider (ai_openai.py and its routing in ai.py).

Simulated provider only: ai.request_json / ai.open_stream are replaced, nothing leaves the process. Covered here: the
translation of a Messages request to the Responses API and of the answer back (text, tool calls, reasoning replay,
usage classes), the routing in ai.call / ai.stream (model of the same tier, OpenAI's key and never Anthropic's, the
reservation and the ledger at OpenAI's prices, long-context rate), consent per provider, what stays Anthropic-only
(web search, SEAR), the settings and status the "Conectar IA" dialog uses, and that the translator itself sends
nothing."""

from _isolation import TMP as _TMP, ai_consent  # noqa: F401  (must come before personalbb_worker)

import ast
import json
import unittest
from pathlib import Path
from unittest import mock

from personalbb_worker import ai, ai_openai, aibudget, connectors, store
from personalbb_worker.net import SourceError

PKG = Path(ai.__file__).resolve().parent
OPUS, HAIKU = "claude-opus-5-5", "claude-haiku-5-5"
SOL, LUNA, ASTRA = "gpt-6.2-sol", "gpt-6-luna", "gpt-6.3-astra"
KEYS = {ai.KEY_NAME: "anthropic-test-key", ai_openai.KEY_NAME: "openai-test-key"}

TOOL = {"name": "run_sql", "description": "Run a read-only query.",
        "input_schema": {"type": "object", "properties": {"sql": {"type": "string"}}, "required": ["sql"]}}


def body(model=OPUS, max_tokens=4_000, **extra) -> dict:
    return {**ai.base_body(model, "medium", max_tokens), "messages": [{"role": "user", "content": "Qual a Selic?"}],
            **extra}


def response(model=SOL, text="A Selic está em 15%.", inp=1_000, out=200, cached=0, written=0, output=None, **extra) -> dict:
    return {"id": "resp_1", "object": "response", "status": "completed", "model": model,
            "output": output if output is not None else [
                {"type": "message", "role": "assistant", "status": "completed",
                 "content": [{"type": "output_text", "text": text, "annotations": []}]}],
            "usage": {"input_tokens": inp, "input_tokens_details": {"cached_tokens": cached, "cache_write_tokens": written},
                      "output_tokens": out, "output_tokens_details": {"reasoning_tokens": 0}, "total_tokens": inp + out},
            **extra}


def sse(*events) -> list[bytes]:
    out = []
    for ev in events:
        out += [f"event: {ev['type']}\n".encode(), f"data: {json.dumps(ev)}\n".encode(), b"\n"]
    return out


class FakeResp(list):
    closed = False

    def close(self):
        self.closed = True


class Base(unittest.TestCase):
    def setUp(self):
        self._clear()
        ai_consent()                                             # Anthropic
        ai.h_consent({"accept": True, "provider": "openai"})     # and OpenAI
        aibudget._seen.clear()
        p = mock.patch.object(ai.secrets, "get", side_effect=lambda n: KEYS.get(n))
        p.start()
        self.addCleanup(p.stop)
        self.addCleanup(self._clear)  # leave no spend, hold, provider or consent behind for the next module

    @staticmethod
    def _clear():
        conn = aibudget._db()
        conn.execute("DELETE FROM ai_usage")
        conn.execute("DELETE FROM ai_reservation")
        conn.commit()
        store.kv_set("ai:settings", json.dumps({}))
        store.kv_set(ai.CONSENT_KEY, json.dumps({"version": None, "at": None}))

    def use(self, provider="openai", **kw):
        store.kv_set("ai:settings", json.dumps({"provider": provider, **kw}))

    def http(self, answer=None):
        """Replace the non-streaming HTTP call; returns the list of (url, headers, json_body) it saw."""
        calls = []

        def fake(url, source, headers=None, json_body=None, timeout=None):
            calls.append((url, dict(headers or {}), json_body))
            out = answer(json_body) if callable(answer) else answer
            if isinstance(out, BaseException):
                raise out
            return dict(out if out is not None else response(json_body.get("model"))), {}
        p = mock.patch.object(ai, "request_json", side_effect=fake)
        p.start()
        self.addCleanup(p.stop)
        return calls

    def streaming(self, lines):
        calls = []

        def fake(url, source, headers=None, json_body=None, timeout=None):
            calls.append((url, dict(headers or {}), json_body))
            return FakeResp(lines)
        p = mock.patch.object(ai, "open_stream", side_effect=fake)
        p.start()
        self.addCleanup(p.stop)
        return calls


class Translation(unittest.TestCase):
    def test_request_carries_system_tools_effort_and_cap(self):
        b = {**ai.base_body(SOL, "high", 8_000), "system": [{"type": "text", "text": "Você é o ASK."},
                                                           {"type": "text", "text": "Cite as fontes."}],
             "tools": [TOOL, {"type": "web_search_20260209", "name": "web_search", "max_uses": 5}],
             "tool_choice": {"type": "auto"}, "messages": [{"role": "user", "content": "oi"}]}
        r = ai_openai.request(b)
        self.assertEqual(r["model"], SOL)
        self.assertEqual(r["instructions"], "Você é o ASK.\nCite as fontes.")
        self.assertEqual(r["max_output_tokens"], 8_000)
        self.assertEqual(r["reasoning"], {"effort": "high"})
        self.assertEqual(r["tools"], [{"type": "function", "name": "run_sql", "description": "Run a read-only query.",
                                       "parameters": TOOL["input_schema"], "strict": False}])  # the server tool is gone
        self.assertEqual(r["tool_choice"], "auto")
        self.assertEqual(r["input"], [{"role": "user", "content": "oi"}])
        self.assertIs(r["store"], False)                         # nothing kept on OpenAI's side
        self.assertEqual(r["include"], ["reasoning.encrypted_content"])
        self.assertNotIn("stream", r)
        self.assertIs(ai_openai.request(b, stream=True)["stream"], True)
        for gone in ("thinking", "output_config", "fallbacks", "system", "messages", "max_tokens"):
            self.assertNotIn(gone, r)

    def test_tool_loop_history_keeps_its_order_and_pairs(self):
        msgs = [
            {"role": "user", "content": [{"type": "text", "text": "Qual a Selic?"}]},
            {"role": "assistant", "content": [
                {"type": "thinking", "thinking": "…", "signature": "sig"},                      # Anthropic's: dropped
                {"type": ai_openai.REASONING_BLOCK, "id": "rs_1", "encrypted_content": "enc"},  # OpenAI's: replayed
                {"type": "text", "text": "Vou consultar."},
                {"type": "tool_use", "id": "call_1", "name": "run_sql", "input": {"sql": "SELECT 1"}},
                {"type": "tool_use", "id": "call_orphan", "name": "run_sql", "input": {}}]},     # never answered
            {"role": "user", "content": [
                {"type": "tool_result", "tool_use_id": "call_1", "content": [{"type": "text", "text": "15.0"}]},
                {"type": "tool_result", "tool_use_id": "call_gone", "content": "x", "is_error": True},  # no call
                {"type": "text", "text": "e a meta?"}]},
        ]
        items = ai_openai.request({"model": SOL, "messages": msgs})["input"]
        self.assertEqual(items, [
            {"role": "user", "content": [{"type": "input_text", "text": "Qual a Selic?"}]},
            {"type": "reasoning", "id": "rs_1", "summary": [], "encrypted_content": "enc"},
            {"role": "assistant", "content": "Vou consultar."},
            {"type": "function_call", "call_id": "call_1", "name": "run_sql", "arguments": '{"sql": "SELECT 1"}'},
            {"type": "function_call_output", "call_id": "call_1", "output": "15.0"},
            {"role": "user", "content": [{"type": "input_text", "text": "e a meta?"}]},
        ])

    def test_documents_images_schema_and_cache_marks(self):
        b = {"model": SOL, "max_tokens": 1_000, "output_config": {"effort": "low", "format": {
            "type": "json_schema", "schema": {"type": "object", "properties": {"a": {"type": "string"}}}}},
            "messages": [{"role": "user", "content": [
                {"type": "document", "title": "balanço", "source": {"type": "base64", "media_type": "application/pdf", "data": "QUJD"}},
                {"type": "image", "source": {"type": "base64", "media_type": "image/png", "data": "REVG"}},
                {"type": "text", "text": "Resuma.", "cache_control": {"type": "ephemeral"}}]}]}
        r = ai_openai.request(b)
        self.assertEqual(r["input"][0]["content"], [
            {"type": "input_file", "filename": "balanço.pdf", "file_data": "data:application/pdf;base64,QUJD"},
            {"type": "input_image", "image_url": "data:image/png;base64,REVG"},
            {"type": "input_text", "text": "Resuma."}])
        self.assertEqual(r["text"]["format"]["type"], "json_schema")
        self.assertEqual(r["text"]["format"]["schema"], b["output_config"]["format"]["schema"])
        self.assertNotIn("prompt_cache_options", r)   # cache_control present: the (reserved) cache write stays on
        plain = ai_openai.request({"model": SOL, "messages": [{"role": "user", "content": "oi"}]})
        self.assertEqual(plain["prompt_cache_options"], {"mode": "explicit"})  # none reserved: none written
        with self.assertRaises(ValueError):
            ai_openai.request({"model": SOL, "messages": [{"role": "user", "content": [
                {"type": "document", "source": {"type": "file", "file_id": "file_1"}}]}]})

    def test_answer_becomes_a_messages_message(self):
        out = [{"type": "reasoning", "id": "rs_1", "summary": [], "encrypted_content": "enc"},
               {"type": "message", "role": "assistant", "content": [{"type": "output_text", "text": "Consultando."}]},
               {"type": "function_call", "id": "fc_1", "call_id": "call_1", "name": "run_sql",
                "arguments": '{"sql": "SELECT 1"}', "status": "completed"},
               {"type": "function_call", "id": "fc_2", "call_id": "call_2", "name": "run_sql", "arguments": "{not json",
                "status": "completed"}]
        m = ai_openai.message(response(output=out, inp=1_200, cached=400, written=300, out=90))
        self.assertEqual(m["stop_reason"], "tool_use")
        self.assertEqual(m["model"], SOL)
        self.assertEqual([b["type"] for b in m["content"]], [ai_openai.REASONING_BLOCK, "text", "tool_use", "tool_use"])
        self.assertEqual(m["content"][2], {"type": "tool_use", "id": "call_1", "name": "run_sql", "input": {"sql": "SELECT 1"}})
        self.assertEqual((m["content"][3]["input"], m["content"][3]["_invalid"]), ({}, True))
        self.assertEqual(m["usage"], {"input_tokens": 500, "cache_read_input_tokens": 400,
                                      "cache_creation_input_tokens": 300, "output_tokens": 90})
        self.assertEqual(ai.echo_content(m["content"])[0]["encrypted_content"], "enc")  # survives the echo

    def test_stop_reasons_and_failure(self):
        self.assertEqual(ai_openai.message(response())["stop_reason"], "end_turn")
        cut = response(status="incomplete", incomplete_details={"reason": "max_output_tokens"})
        self.assertEqual(ai_openai.message(cut)["stop_reason"], "max_tokens")
        refused = response(output=[{"type": "message", "content": [{"type": "refusal", "refusal": "Não posso."}]}])
        m = ai_openai.message(refused)
        self.assertEqual((m["stop_reason"], ai.text_of(m)), ("refusal", "Não posso."))
        plain = ai_openai.message(response(output=[
            {"type": "reasoning", "id": "rs", "encrypted_content": "enc"},
            {"type": "message", "content": [{"type": "output_text", "text": "fim"}]}]))
        self.assertEqual([b["type"] for b in plain["content"]], ["text"])  # no tool call: no reasoning to replay
        with self.assertRaises(SourceError) as cm:
            ai_openai.message({"status": "failed", "error": {"message": "server exploded"}})
        self.assertIn("server exploded", str(cm.exception))


class Prices(unittest.TestCase):
    def test_openai_models_use_their_own_table(self):
        u = {"input_tokens": 1_000_000, "output_tokens": 1_000_000}
        self.assertAlmostEqual(ai.cost_of(SOL, {"input_tokens": 100_000, "output_tokens": 100_000}), 0.2 + 1.0)
        self.assertAlmostEqual(ai.cost_of(ASTRA, u), 16.0 + 60.0)  # above 272K input: 2 × input, 1.5 × output
        self.assertAlmostEqual(ai.cost_of(LUNA, {"input_tokens": 100_000, "cache_read_input_tokens": 100_000,
                                                 "cache_creation_input_tokens": 50_000, "output_tokens": 10_000}),
                               (100_000 * 0.10 + 100_000 * 0.01 + 50_000 * 0.125 + 10_000 * 0.50) / 1e6)
        self.assertIsNone(ai_openai.rates(OPUS, 10))
        # an answer names the dated snapshot that served it: charged as its model; another variant is not assumed
        self.assertEqual(ai_openai.priced(SOL + "-2026-11-03"), SOL)
        self.assertAlmostEqual(ai.cost_of(SOL + "-2026-11-03", {"input_tokens": 100_000, "output_tokens": 100_000}), 0.2 + 1.0)
        self.assertIsNone(ai_openai.priced(SOL + "-pro"))
        self.assertIsNone(ai_openai.priced(""))
        self.assertAlmostEqual(ai.cost_of(OPUS, u), 4.0 + 20.0)    # Claude prices untouched
        self.assertEqual(aibudget.dearest(), "claude-fable-5-1")   # "no price entry" still means Anthropic's dearest


class Routing(Base):
    def test_call_goes_to_openai_with_its_key_model_and_prices(self):
        self.use("openai")
        calls = self.http()
        msg = ai.call("optimize", body(OPUS))
        url, headers, sent = calls[0]
        self.assertEqual(url, "https://api.openai.com/v1/responses")
        self.assertEqual(headers, {"Authorization": "Bearer openai-test-key"})   # never Anthropic's key or headers
        self.assertEqual(sent["model"], SOL)                                      # the main model of the tier
        self.assertEqual((msg["model"], ai.text_of(msg)), (SOL, "A Selic está em 15%."))
        self.assertAlmostEqual(msg["_cost"], (1_000 * 2.0 + 200 * 10.0) / 1e6)
        row = store.rows("SELECT model, input, output, cost FROM ai_usage")[0]
        self.assertEqual((row["model"], row["input"], row["output"]), (SOL, 1_000, 200))
        res = store.rows("SELECT model, state, worst FROM ai_reservation")[0]
        self.assertEqual((res["model"], res["state"]), (SOL, "settled"))
        self.assertGreaterEqual(res["worst"], msg["_cost"])                       # reserved at OpenAI's prices, no fallback
        self.assertIsNone(store.rows("SELECT note FROM ai_reservation")[0]["note"])  # priced from OpenAI's table: no "sem preço"
        curve = aibudget._curve(body(SOL), res_tokens(body(SOL)))                # one attempt, Sol's prices
        self.assertEqual(curve["priced_as"], SOL)
        self.assertAlmostEqual(res["worst"], curve["fixed"] + 4_000 * 10.0 / 1e6)

    def test_cheapest_claude_model_maps_to_the_fast_model_and_settings_choose_both(self):
        self.use("openai")
        calls = self.http()
        ai.call("optimize", body(HAIKU))
        self.assertEqual(calls[-1][2]["model"], LUNA)
        self.use("openai", openai_model=ASTRA, openai_fast_model="gpt-6.1-terra")
        ai.call("optimize", body(OPUS))
        ai.call("optimize", body(ai.cheapest_model()))
        ai.call("optimize", body(SOL))                       # an OpenAI id is sent as asked
        self.assertEqual([c[2]["model"] for c in calls[1:]], [ASTRA, "gpt-6.1-terra", SOL])
        self.assertEqual(ai.ask_mode("normal")["model"], ASTRA)
        self.assertEqual(ai.ask_mode("fast")["label"], "GPT-6.1 Terra")

    def test_anthropic_stays_as_it_was_and_drops_openai_reasoning(self):
        self.use("anthropic")
        calls = self.http(lambda b: {"model": b["model"], "stop_reason": "end_turn",
                                     "content": [{"type": "text", "text": "ok"}],
                                     "usage": {"input_tokens": 10, "output_tokens": 5}})
        thread = [{"role": "user", "content": "oi"},
                  {"role": "assistant", "content": [{"type": ai_openai.REASONING_BLOCK, "id": "rs", "encrypted_content": "e"},
                                                    {"type": "text", "text": "olá"}]},
                  {"role": "user", "content": "e agora?"}]
        ai.call("optimize", body(OPUS, messages=thread))
        url, headers, sent = calls[0]
        self.assertEqual(url, f"{ai.API}/messages")
        self.assertEqual(headers["x-api-key"], "anthropic-test-key")
        self.assertEqual(sent["model"], OPUS)
        self.assertEqual(sent["messages"][1]["content"], [{"type": "text", "text": "olá"}])
        self.assertEqual(sent["fallbacks"], "default")

    def test_stream_yields_text_and_tool_starts_and_settles(self):
        self.use("openai")
        call = {"type": "function_call", "id": "fc_1", "call_id": "call_1", "name": "run_sql", "arguments": ""}
        final = response(output=[
            {"type": "message", "role": "assistant", "content": [{"type": "output_text", "text": "Vou consultar."}]},
            {**call, "arguments": '{"sql": "SELECT 1"}', "status": "completed"}], inp=2_000, out=120)
        calls = self.streaming(sse(
            {"type": "response.created", "response": {"model": SOL, "status": "in_progress"}},
            {"type": "response.output_item.added", "output_index": 0, "item": {"type": "message", "content": []}},
            {"type": "response.output_text.delta", "output_index": 0, "content_index": 0, "delta": "Vou "},
            {"type": "response.output_text.delta", "output_index": 0, "content_index": 0, "delta": "consultar."},
            {"type": "response.output_item.added", "output_index": 1, "item": call},
            {"type": "response.function_call_arguments.delta", "output_index": 1, "delta": '{"sql": "SELECT 1"}'},
            {"type": "response.completed", "response": final}))
        gen = ai.stream("ask", body(OPUS, tools=[TOOL]))
        seen = []
        try:
            while True:
                seen.append(next(gen))
        except StopIteration as stop:
            msg = stop.value
        self.assertEqual(seen, [("text", "Vou "), ("text", "consultar."),
                                ("start", {"type": "tool_use", "id": "call_1", "name": "run_sql", "input": {}})])
        self.assertEqual(msg["stop_reason"], "tool_use")
        self.assertEqual(msg["content"][1]["input"], {"sql": "SELECT 1"})
        self.assertAlmostEqual(msg["_cost"], (2_000 * 2.0 + 120 * 10.0) / 1e6)
        url, headers, sent = calls[0]
        self.assertEqual((url, sent["stream"], sent["model"]), ("https://api.openai.com/v1/responses", True, SOL))
        self.assertEqual(headers, {"Authorization": "Bearer openai-test-key"})
        self.assertEqual(store.rows("SELECT state FROM ai_reservation")[0]["state"], "settled")

    def test_interrupted_stream_is_booked_as_an_estimate(self):
        self.use("openai")
        self.streaming(sse({"type": "response.created", "response": {"model": SOL}},
                           {"type": "response.output_text.delta", "output_index": 0, "content_index": 0, "delta": "Parcial"}))
        gen = ai.stream("ask", body(OPUS))
        try:
            while True:
                next(gen)
        except StopIteration as stop:
            msg = stop.value
        self.assertTrue(msg["_estimated"])
        self.assertEqual(ai.text_of(msg), "Parcial")
        res = store.rows("SELECT state, basis, cost, worst FROM ai_reservation")[0]
        self.assertEqual((res["state"], res["basis"]), ("estimated", "streamed"))
        self.assertLessEqual(res["cost"], res["worst"])

    def test_http_error_releases_the_reservation_and_names_openai(self):
        self.use("openai")
        self.http(SourceError("OpenAI", "HTTP 401", 401))
        with self.assertRaises(SourceError) as cm:
            ai.call("optimize", body(OPUS))
        self.assertIn("OPENAI_API_KEY", str(cm.exception))
        self.assertEqual(store.rows("SELECT state FROM ai_reservation")[0]["state"], "released")
        self.assertEqual(store.rows("SELECT * FROM ai_usage"), [])

    def test_web_search_and_sear_stay_with_anthropic(self):
        self.use("openai", allow_web=True)
        s = ai.settings()
        self.assertTrue(s["allow_web"])                      # the saved choice is kept for when Anthropic is back
        self.assertFalse(ai.web_on(s))
        self.assertFalse(ai.web_allowed(s, None, []))
        calls = self.http()
        with self.assertRaises(ValueError):
            ai.call("sear", body(OPUS))
        self.assertEqual(calls, [])
        self.assertEqual(store.rows("SELECT * FROM ai_reservation"), [])
        self.use("anthropic", allow_web=True)
        self.assertTrue(ai.web_allowed(ai.settings(), None, []))

    def test_count_tokens_and_ping_use_the_active_provider(self):
        self.use("openai")
        calls = self.http(lambda b: {"object": "response.input_tokens", "input_tokens": 321} if b else
                          {"data": [{"id": SOL}, {"id": LUNA}, {"id": "gpt-image-2.6-flare"}]})
        self.assertEqual(ai.count_tokens({"model": OPUS, "messages": [{"role": "user", "content": "oi"}],
                                          "thinking": {"type": "adaptive"}}), 321)
        url, headers, sent = calls[0]
        self.assertEqual(url, "https://api.openai.com/v1/responses/input_tokens")
        self.assertEqual(sorted(sent), ["input", "model"])
        self.assertEqual(sent["model"], SOL)
        line = ai.ping("openai")
        self.assertEqual(calls[1][0], "https://api.openai.com/v1/models")
        self.assertIn("GPT-6.2 Sol, GPT-6 Luna", line)
        self.assertNotIn("openai-test-key", line)


def res_tokens(b: dict) -> int:
    base, _, sizes = aibudget._prefixes(b)
    return base + sum(sizes) + aibudget.OVERHEAD_TOKENS


class ConsentAndKeys(Base):
    def test_consent_is_per_provider(self):
        self._clear()
        self.use("openai")
        calls = self.http()
        ai.h_consent({"accept": True, "provider": "anthropic"})  # the user accepted Anthropic only
        self.assertTrue(ai.consent("anthropic")["given"])
        self.assertFalse(ai.consent()["given"])               # the active provider is OpenAI
        with self.assertRaises(ai.ConsentRequired) as cm:
            ai.call("optimize", body(OPUS))
        self.assertIn("OpenAI", str(cm.exception))
        self.assertEqual((cm.exception.status, cm.exception.payload["code"]), (403, "consent_required"))
        self.assertEqual(calls, [])
        c = ai.h_consent({"accept": True})                    # no provider named: the active one
        self.assertTrue(c["given"])
        ai.call("optimize", body(OPUS))
        self.assertEqual(len(calls), 1)
        ai.h_consent({"accept": False, "provider": "anthropic"})
        self.assertFalse(ai.consent("anthropic")["given"])
        self.assertTrue(ai.consent("openai")["given"])        # withdrawing one leaves the other
        ai.h_consent({"accept": False, "provider": "openai"})
        self.assertEqual(ai.consent("openai"), {"given": False, "at": None, "version": None, "required_version": 1})
        with self.assertRaises(ValueError):
            ai.h_consent({"accept": True, "provider": "gemini"})

    def test_missing_key_is_named_and_nothing_is_sent(self):
        self.use("openai")
        calls = self.http()
        with mock.patch.dict(KEYS, {ai_openai.KEY_NAME: ""}):
            with self.assertRaises(ValueError) as cm:
                ai.call("optimize", body(OPUS))
            self.assertFalse(ai.status()["key"])
        self.assertIn("OPENAI_API_KEY", str(cm.exception))
        self.assertEqual(calls, [])
        self.assertEqual(store.rows("SELECT * FROM ai_reservation"), [])

    def test_settings_and_status_for_the_connect_dialog(self):
        st = ai.status()
        self.assertEqual((st["provider"], st["key"]), ("anthropic", True))
        self.assertEqual([p["id"] for p in st["providers"]], ["anthropic", "openai"])
        st = ai.save_settings({"provider": "openai", "openai_model": ASTRA})
        self.assertEqual((st["provider"], st["settings"]["openai_model"], st["settings"]["model"]), ("openai", ASTRA, OPUS))
        oa = st["providers"][1]
        self.assertEqual((oa["active"], oa["key"], oa["model"], oa["fast_model"], oa["secret"], oa["web_search"]),
                         (True, True, ASTRA, LUNA, "OPENAI_API_KEY", False))
        self.assertEqual([m["id"] for m in oa["models"]], list(ai_openai.PRICES))
        self.assertNotIn("openai-test-key", json.dumps(st))   # the status never carries a key
        self.assertNotIn("anthropic-test-key", json.dumps(st))
        for bad in ({"provider": "gemini"}, {"openai_model": "gpt-4"}, {"openai_fast_model": OPUS}):
            with self.assertRaises(ValueError):
                ai.save_settings(bad)
        store.kv_set("ai:settings", json.dumps({"provider": "x", "openai_model": "gone"}))
        s = ai.settings()
        self.assertEqual((s["provider"], s["openai_model"]), ("anthropic", SOL))  # unknown saved values fall back

    def test_the_connector_is_registered_with_its_secret(self):
        c = next(x for x in connectors.CONNECTORS if x["id"] == "openai")
        self.assertEqual((c["secret"], c["source"]), ("OPENAI_API_KEY", "OpenAI"))


class NoBypass(unittest.TestCase):
    def test_the_translator_sends_nothing(self):
        """ai_openai.py has no HTTP of its own: the only requests to OpenAI leave from ai.py's four functions."""
        tree = ast.parse((PKG / "ai_openai.py").read_text(encoding="utf-8"))
        imported = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                imported |= {a.name.split(".")[0] for a in node.names}
            elif isinstance(node, ast.ImportFrom):
                imported |= {a.name for a in node.names} | {(node.module or "").split(".")[0]}
        self.assertEqual(imported & {"urllib", "http", "socket", "ssl", "requests", "request_json", "open_stream",
                                     "post_json", "get_bytes", "secrets", "store"}, set())

    def test_only_ai_py_reaches_the_openai_endpoint(self):
        src = (PKG / "ai.py").read_text(encoding="utf-8")
        tree = ast.parse(src)
        users = set()
        for fn in [n for n in ast.walk(tree) if isinstance(n, ast.FunctionDef)]:
            if any(isinstance(n, ast.Attribute) and n.attr == "API" and isinstance(n.value, ast.Name)
                   and n.value.id in ("wire", "ai_openai") for n in ast.walk(fn)):
                users.add(fn.name)
                code = ast.get_source_segment(src, fn)
                if fn.name in ("call", "stream"):
                    send = "request_json(" if fn.name == "call" else "open_stream("
                    self.assertLess(code.index("aibudget.reserve("), code.index(send), fn.name)
                    self.assertLess(code.index("require_consent()"), code.index("_route("), fn.name)
        self.assertEqual(users, {"call", "stream", "count_tokens", "ping"})
        offenders = []
        for path in sorted(PKG.rglob("*.py")):
            text = path.read_text(encoding="utf-8")
            if "api.openai.com" in text and path.name not in ("ai_openai.py", "sources_inventory.py"):
                offenders.append(f"{path.name}: names the API host")
            if path.name in ("ai.py", "ai_openai.py"):
                continue
            for node in ast.walk(ast.parse(text)):
                if isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name) and node.value.id == "ai_openai" \
                        and node.attr in ("API", "headers", "request", "count_request", "Acc"):
                    offenders.append(f"{path.name}:{node.lineno}: ai_openai.{node.attr}")
        self.assertEqual(offenders, [])


if __name__ == "__main__":
    unittest.main()
