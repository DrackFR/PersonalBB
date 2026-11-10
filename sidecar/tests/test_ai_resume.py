"""ASK: a conversation whose answer was cut while its tools ran (UI reloaded, worker stopped) is saved with tool_use
blocks and no tool_result; ai.repair_tool_pairs completes them on load, so the next question is not an API 400."""

from _isolation import TMP as _TMP  # noqa: F401

import json
import unittest

from personalbb_worker import ai


def use(*ids):
    return {"role": "assistant", "content": [{"type": "text", "text": "vou consultar"}] +
            [{"type": "tool_use", "id": i, "name": "api_get", "input": {"path": "/api/ffld/WEGE3"}} for i in ids]}


def q(text):
    return {"role": "user", "content": [{"type": "text", "text": text}]}


def pairs_ok(msgs) -> bool:
    for i, m in enumerate(msgs):
        if m.get("role") != "assistant" or not isinstance(m.get("content"), list):
            continue
        ids = {b["id"] for b in m["content"] if b.get("type") == "tool_use"}
        if not ids:
            continue
        nxt = msgs[i + 1] if i + 1 < len(msgs) else None
        if not nxt or nxt.get("role") != "user":
            return False
        blocks = nxt["content"]
        lead = []
        for b in blocks:  # tool_results must come first in the user message
            if b.get("type") != "tool_result":
                break
            lead.append(b["tool_use_id"])
        if not ids <= set(lead):
            return False
    return True


class RepairTest(unittest.TestCase):
    def test_cut_at_the_end(self):
        msgs = [q("perfil"), use("a", "b")]
        out = ai.repair_tool_pairs(msgs)
        self.assertTrue(pairs_ok(out))
        self.assertEqual(len(out), 3)
        self.assertTrue(all(b["is_error"] and b["content"] == ai.INTERRUPTED for b in out[2]["content"]))
        self.assertEqual(msgs, [q("perfil"), use("a", "b")])  # the input list is not changed in place

    def test_next_question_already_appended(self):
        """The case seen live: the cut answer, then the user's next question in the same user message slot."""
        out = ai.repair_tool_pairs([q("perfil"), use("a", "b"), q("valuation")])
        self.assertTrue(pairs_ok(out))
        self.assertEqual(len(out), 3)
        self.assertEqual([b["type"] for b in out[2]["content"]], ["tool_result", "tool_result", "text"])
        self.assertEqual(out[2]["content"][-1]["text"], "valuation")

    def test_partial_results_completed(self):
        part = {"role": "user", "content": [{"type": "tool_result", "tool_use_id": "a", "content": "[T1] ok"}]}
        out = ai.repair_tool_pairs([use("a", "b"), part])
        self.assertTrue(pairs_ok(out))
        self.assertEqual([b["tool_use_id"] for b in out[1]["content"]], ["a", "b"])
        self.assertEqual(out[1]["content"][0]["content"], "[T1] ok")  # the real result is kept

    def test_complete_conversation_unchanged(self):
        done = {"role": "user", "content": [{"type": "tool_result", "tool_use_id": "a", "content": "ok"}]}
        msgs = [q("x"), use("a"), done, {"role": "assistant", "content": [{"type": "text", "text": "resposta"}]}]
        self.assertEqual(ai.repair_tool_pairs(msgs), msgs)

    def test_server_tools_and_odd_shapes_left_alone(self):
        web = {"role": "assistant", "content": [{"type": "server_tool_use", "id": "s1", "name": "web_search"},
                                                 {"type": "web_search_tool_result", "tool_use_id": "s1", "content": []}]}
        msgs = [q("x"), web, {"role": "user", "content": "texto simples"}, {"role": "system", "content": "nudge"}]
        self.assertEqual(ai.repair_tool_pairs(msgs), msgs)
        self.assertEqual(ai.repair_tool_pairs([]), [])

    def test_load_conv_repairs_a_saved_conversation(self):
        conv = {"id": "f" * 16, "title": "t", "messages": [q("perfil"), use("a")], "transcript": [], "created": "x",
                "fncat": None}
        ai._save_conv(conv, {})
        loaded = ai._load_conv("f" * 16)
        self.assertTrue(pairs_ok(loaded["messages"]))
        self.assertEqual(json.loads(json.dumps(loaded["messages"]))[-1]["content"][0]["tool_use_id"], "a")


import test_ai_charts as tac  # noqa: E402 — module import: its TestCase classes are not collected twice
from test_ai_cite import text_turn, tool_turn  # noqa: E402


class FinalOutputsTest(unittest.TestCase):
    """The answer written together with its charts / tables / chips ends the turn: one more model call would only
    write the answer again (seen live in the W5-3 workflow run, which nearly doubled the cost of those steps)."""
    setUp = tac.StreamTest.setUp
    tearDown = tac.StreamTest.tearDown
    _run = tac.StreamTest._run

    TABLE = {"title": "Scores", "columns": [{"key": "a", "type": "number"}], "rows": [{"a": 4}], "source": "T1"}

    def test_answer_with_table_and_chips_is_one_call(self):
        turns = [tool_turn([("a1", "api_get", {"path": "/api/prices/PETR4?years=1"})]),
                 tac.text_and_tools("O Piotroski caiu para 4/9 [T1].",
                                    [("t1", "show_table", self.TABLE),
                                     ("f1", "suggest_followups", {"questions": ["E o Altman?", "E os pares?"]})])]
        events, sent = self._run(turns, {"text": "scores da WEGE3"})  # a third call would pop an empty list
        self.assertEqual(len(sent), 2)
        self.assertEqual(sum(1 for e in events if e["type"] == "table"), 1)
        self.assertTrue(any(e["type"] == "followups" for e in events))
        self.assertEqual("".join(e["delta"] for e in events if e["type"] == "text"), "O Piotroski caiu para 4/9 [T1].")
        conv = ai._load_conv(events[0]["id"])
        self.assertTrue(pairs_ok(conv["messages"]))  # the outputs' tool_results are saved: a follow-up can go on
        events2, sent2 = self._run([text_turn("Altman 6,98 [T1].")], {"conv_id": events[0]["id"], "text": "e o Altman?"})
        self.assertEqual(len(sent2), 1)
        self.assertTrue(pairs_ok(sent2[0]["messages"]))

    def test_chart_alone_without_text_still_continues(self):
        turns = [tool_turn([("a1", "api_get", {"path": "/api/prices/PETR4?years=1"}), ("c1", "show_chart", tac.chart_input())]),
                 text_turn("Subiu 3% [T1].")]
        _, sent = self._run(turns, {"text": "gráfico"})
        self.assertEqual(len(sent), 2)

    def test_rejected_output_goes_back_to_the_model(self):
        bad = tac.chart_input(data=[{"date": "2026-01-01", "close": "alto"}])
        turns = [tac.text_and_tools("Segue o gráfico.", [("c1", "show_chart", bad)]), text_turn("Sem gráfico: dado inválido.")]
        events, sent = self._run(turns, {"text": "gráfico"})
        self.assertEqual(len(sent), 2)
        self.assertTrue(sent[1]["messages"][-1]["content"][0]["is_error"])


if __name__ == "__main__":
    unittest.main()
