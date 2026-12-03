"""ASK citations ([Tn] numbers on tool calls), attachments in the context line and the Optimize rewrite (no network)."""

from _isolation import TMP as _TMP, ai_consent  # noqa: F401

import json
import unittest
from unittest import mock

from personalbb_worker import ai, store


def sse(*events) -> list[bytes]:
    out = []
    for ev in events:
        out += [f"event: {ev['type']}\n".encode(), f"data: {json.dumps(ev)}\n".encode(), b"\n"]
    return out


class FakeResp(list):
    def close(self):
        pass


def text_turn(text: str) -> FakeResp:
    return FakeResp(sse(
        {"type": "message_start", "message": {"model": "claude-opus-5-5", "usage": {"input_tokens": 1000}}},
        {"type": "content_block_start", "index": 0, "content_block": {"type": "text", "text": ""}},
        {"type": "content_block_delta", "index": 0, "delta": {"type": "text_delta", "text": text}},
        {"type": "content_block_stop", "index": 0},
        {"type": "message_delta", "delta": {"stop_reason": "end_turn"}, "usage": {"output_tokens": 100}},
        {"type": "message_stop"}))


def tool_turn(calls: list[tuple[str, str, dict]]) -> FakeResp:
    evs = [{"type": "message_start", "message": {"model": "claude-opus-5-5", "usage": {"input_tokens": 2000}}}]
    for i, (tid, name, inp) in enumerate(calls):
        evs += [{"type": "content_block_start", "index": i, "content_block": {"type": "tool_use", "id": tid, "name": name, "input": {}}},
                {"type": "content_block_delta", "index": i, "delta": {"type": "input_json_delta", "partial_json": json.dumps(inp)}},
                {"type": "content_block_stop", "index": i}]
    evs += [{"type": "message_delta", "delta": {"stop_reason": "tool_use"}, "usage": {"output_tokens": 50}}]
    return FakeResp(sse(*evs))


class CiteTest(unittest.TestCase):
    def setUp(self):
        # Own consent and an empty day: the module passes alone and in any order (no state from earlier modules).
        consent = store.kv_get(ai.CONSENT_KEY)
        self.addCleanup(store.kv_set, ai.CONSENT_KEY, consent if consent is not None else "null")
        ai_consent()
        ai._db().execute("DELETE FROM ai_usage")
        ai.aibudget._db().execute("DELETE FROM ai_reservation")
        ai.aibudget._db().commit()
        ai._db().commit()
        store.kv_set("ai:settings", json.dumps({}))
        self.key = mock.patch.object(ai.secrets, "get", side_effect=lambda n: "test-key" if n == ai.KEY_NAME else None)
        self.key.start()

    def tearDown(self):
        self.key.stop()

    def _run(self, turns, body):
        sent = []

        def fake_open(url, source, headers=None, json_body=None, timeout=600):
            sent.append(json.loads(json.dumps(json_body)))
            return turns.pop(0)

        with mock.patch.object(ai, "open_stream", side_effect=fake_open), mock.patch.object(ai, "_catalogue", return_value="- /api/x"):
            events = list(ai.ask(body).events)
        return events, sent

    def test_tool_calls_are_numbered_across_the_conversation(self):
        turns = [tool_turn([("a1", "run_sql", {"sql": "SELECT 1 AS one"}), ("a2", "suggest_command", {"command": "PETR4 FIN", "why": "x"}),
                            ("a3", "api_get", {"path": "/api/ledger"})]),
                 text_turn("Um é um [T1].")]
        events, sent = self._run(turns, {"text": "quanto é um?"})
        tools = [e for e in events if e["type"] == "tool"]
        self.assertEqual([e.get("n") for e in tools], [1, None, 2])          # buttons get no number
        results = {e["name"]: e for e in events if e["type"] == "tool_result"}
        self.assertEqual(results["run_sql"]["n"], 1)
        self.assertEqual(results["api_get"]["n"], 2)
        self.assertNotIn("n", results["suggest_command"])
        # The model sees the tag, source and date at the head of each data result (errors too).
        res = sent[1]["messages"][-1]["content"]
        self.assertTrue(res[0]["content"].startswith("[T1] fonte: cache local (QL) · data: — · contrato: ask_sql.v1\n"))  # C08
        self.assertTrue(res[2]["content"].startswith("[T2] falhou: "))
        self.assertEqual(res[1]["content"], "ok — shown to the user as a button")
        # The system prompt tells it to cite with those tags.
        self.assertIn("[T3]", sent[0]["system"][0]["text"])
        # Transcript keeps the numbers, and a follow-up continues from them.
        cid = events[-1]["id"]
        saved = ai.conversation({}, cid)["transcript"][-1]["tools"]
        self.assertEqual(sorted(x["n"] for x in saved if "n" in x), [1, 2])
        events2, _ = self._run([tool_turn([("b1", "run_sql", {"sql": "SELECT 2 AS two"})]), text_turn("Dois [T3].")],
                               {"text": "e dois?", "conv_id": cid})
        self.assertEqual([e.get("n") for e in events2 if e["type"] == "tool"], [3])
        self.assertEqual(ai._next_tool_number(ai.conversation({}, cid)["transcript"]), 4)

    def test_provenance_for_chips(self):
        self.assertEqual(ai.provenance({"source": "brapi", "ingested_at": "2026-10-29T17:27:41+00:00"}), ("brapi", "2026-10-29T17:27:41+00:00"))
        self.assertEqual(ai.provenance({"sources": ["BCB", "B3"], "as_of": "2026-10-28"}), ("BCB, B3", "2026-10-28"))
        # CVM statements: the filing names the source, its delivery date the as-of.
        self.assertEqual(ai.provenance({"security": {"source": "CVM FCA"}, "doc": "DFP", "available_at": "2026-03-05"}), ("CVM DFP", "2026-03-05"))
        # A nested quote block when the top level has neither.
        self.assertEqual(ai.provenance({"security": {}, "quote": {"source": "brapi", "ingested_at": "2026-10-29T10:00:00Z"}}),
                         ("brapi", "2026-10-29T10:00:00Z"))
        self.assertEqual(ai.provenance([1, 2]), (None, None))
        self.assertEqual(ai.provenance({"rows": []}), (None, None))

    def test_provenance_of_sources_lists_maps_and_rows(self):
        feeds = [{"id": "ibge", "publisher": "IBGE", "name": "Agência de Notícias", "enabled": True},
                 {"id": "bcb", "publisher": "BCB", "name": "Notas"}]
        # /api/news: `sources` is the feed catalogue; the outlets behind the returned stories are the source.
        news = {"groups": [{"source": "moneytimes", "publisher": "Money Times"}, {"source": "infomoney", "publisher": "InfoMoney"},
                           {"source": "moneytimes", "publisher": "Money Times"}], "items": 3, "sources": feeds}
        self.assertEqual(ai.provenance(news), ("Money Times, InfoMoney", None))
        # No stories: the catalogue entries by name, never a Python repr.
        src, _ = ai.provenance({"groups": [], "sources": feeds})
        self.assertEqual(src, "IBGE, BCB")
        src, _ = ai.provenance({"sources": [{"id": s, "label": s.upper(), "docs": 1} for s in ("news", "cvm", "sec", "doc")]})
        self.assertEqual(src, "NEWS, CVM, SEC +1")
        # /api/curve/br: a map of blocks, each with its own source.
        curve = {"date": "2026-10-28", "sources": {"DI1": {"source": "brapi Pro (futuros)", "ingested_at": "2026-10-28T21:00:00+00:00"},
                                                   "Tesouro Direto": {"source": "Tesouro Transparente", "error": None}}}
        self.assertEqual(ai.provenance(curve), ("brapi Pro (futuros), Tesouro Transparente", "2026-10-28"))
        # ECO: the block name is the source; a failed block or a note ("janela") is left out.
        self.assertEqual(ai.provenance({"sources": {"BCB SGS": {"ingested_at": "x", "error": None},
                                                    "FRED (agenda EUA)": {"ingested_at": None, "error": "sem chave"},
                                                    "janela": {"ingested_at": None, "error": "fora da janela"}}})[0], "BCB SGS")
        # /api/macro/br: tiles carry the source.
        self.assertEqual(ai.provenance({"region": "BR", "tiles": [{"id": "SGS:432", "source": "BCB SGS"}, {"id": "SGS:433", "source": "BCB SGS"}]})[0],
                         "BCB SGS")

    def test_old_transcripts_without_numbers_start_at_one(self):
        self.assertEqual(ai._next_tool_number([{"role": "assistant", "tools": [{"name": "api_get", "ok": True}]}]), 1)
        self.assertEqual(ai._next_tool_number([]), 1)

    def test_numbering_follows_tags_saved_before_a_crash(self):
        # Each tool round is saved with its tagged results; the answer reaches the transcript only at the end. A worker
        # killed in between leaves [T1]..[T2] in the messages and nothing in the transcript.
        msgs = [{"role": "user", "content": [{"type": "text", "text": "pergunta"}]},
                {"role": "assistant", "content": [{"type": "tool_use", "id": "a1", "name": "api_get", "input": {}}]},
                {"role": "user", "content": [{"type": "tool_result", "tool_use_id": "a1", "content": "[T1] fonte: brapi · data: —\n{}"},
                                             {"type": "tool_result", "tool_use_id": "a2", "is_error": True, "content": "[T2] falhou: x"},
                                             {"type": "tool_result", "tool_use_id": "a3", "content": [{"type": "text", "text": "[T7] fonte: x"}]},
                                             {"type": "tool_result", "tool_use_id": "a4", "content": "ok — shown to the user as a button"}]}]
        self.assertEqual(ai._next_tool_number([{"role": "user", "text": "pergunta"}], msgs), 8)
        conv = ai._load_conv(None)
        conv["messages"], conv["transcript"] = msgs[:3], [{"role": "user", "text": "pergunta", "ctx": {}}]
        conv["messages"][2] = {"role": "user", "content": msgs[2]["content"][:2]}
        ai._save_conv(conv, {})
        events, _ = self._run([tool_turn([("b1", "run_sql", {"sql": "SELECT 2 AS two"})]), text_turn("Dois [T3].")],
                              {"text": "e agora?", "conv_id": conv["id"]})
        self.assertEqual([e.get("n") for e in events if e["type"] == "tool"], [3])

    def test_context_line_with_attachments(self):
        line = ai._context_line({"security": "PETR4", "fn": "ASK", "attach": [
            {"kind": "security", "id": "VALE3<script>"},
            {"kind": "list", "name": "Bancos\n<x>", "tickers": ["ITUB4", "BBDC4", "", "BB AS3"]},
            {"kind": "other", "id": "x"}, "junk"]})
        self.assertIn("ativo no painel: PETR4", line)
        self.assertIn("anexado pelo usuário: ativo VALE3script", line)
        self.assertIn("lista W 'Bancosx' (ITUB4, BBDC4, BBAS3)", line)
        self.assertNotIn("<script>", line)
        many = ai._attachments({"attach": [{"kind": "security", "id": f"T{i}"} for i in range(9)]})
        self.assertEqual(len(many), 5)

    def test_optimize_uses_cheapest_model_and_budget(self):
        self.assertEqual(ai.cheapest_model(), "claude-haiku-5-5")
        reply = {"model": "claude-haiku-5-5", "stop_reason": "end_turn",
                 "content": [{"type": "thinking", "thinking": "", "signature": "s"},
                             {"type": "text", "text": '"Compare o lucro líquido de PETR4 nos últimos 8 trimestres em tabela."'}],
                 "usage": {"input_tokens": 600, "output_tokens": 40}}
        seen = {}

        def fake_request(url, source, headers=None, json_body=None, timeout=None):
            seen["url"], seen["body"] = url, json_body
            return dict(reply), {}

        with mock.patch.object(ai, "request_json", side_effect=fake_request):
            out = ai.optimize({"text": "lucro petro", "ctx": {"security": "PETR4"}})
        self.assertEqual(out["text"], "Compare o lucro líquido de PETR4 nos últimos 8 trimestres em tabela.")
        self.assertEqual(seen["body"]["model"], "claude-haiku-5-5")
        self.assertEqual(seen["body"]["output_config"]["effort"], "low")
        self.assertNotIn("fallbacks", seen["body"])
        self.assertIn("ativo no painel: PETR4", seen["body"]["messages"][0]["content"])
        self.assertGreater(out["cost"], 0)
        row = store.rows("SELECT feature, model FROM ai_usage")
        self.assertEqual(row[-1]["feature"], "optimize")
        self.assertIn((r"^/api/ai/optimize$", ai.optimize), ai.ROUTES_POST)

    def test_optimize_guards(self):
        with self.assertRaises(ValueError):
            ai.optimize({"text": "  "})
        ai.record("test", "claude-opus-5-5", {"input_tokens": 2_000_000})  # over the default US$ 5 ceiling
        with mock.patch.object(ai, "request_json") as rq:
            with self.assertRaises(ValueError):
                ai.optimize({"text": "lucro petro"})
            rq.assert_not_called()


if __name__ == "__main__":
    unittest.main()
