"""PBQuant Assistant (pbq_assistant.py): the notebook is reached only through actions the shell must answer, the
conversation resumes with their results, and the gates of ASK (consent, key) come first. Scripted model: ai.call is
replaced, nothing leaves the process."""
from _isolation import ai_consent  # noqa: F401  (must come before personalbb_worker)

import json
import unittest
from unittest import mock

from personalbb_worker import admission, ai, pbq_assistant as pa


def text(t):
    return {"type": "text", "text": t}


def use(tool_id, tool, **inp):
    return {"type": "tool_use", "id": tool_id, "name": tool, "input": inp}


def msg(*content, stop=None):
    stop = stop or ("tool_use" if any(b["type"] == "tool_use" for b in content) else "end_turn")
    return {"stop_reason": stop, "content": list(content), "_cost": 0.01}


class Base(unittest.TestCase):
    def setUp(self):
        ai_consent(True)
        pa._sessions.clear()
        self.requests = []
        self.script = []

        def call(feature, body, **kw):
            self.requests.append(json.loads(json.dumps(body)))
            return self.script.pop(0)

        for target, attr, how in ((ai, "call", {"side_effect": call}), (ai, "_key", {"return_value": "k"}),
                                  (ai, "_check_budget", {"return_value": None}), (ai, "spent", {"return_value": 0.0})):
            p = mock.patch.object(target, attr, **how)
            p.start()
            self.addCleanup(p.stop)

    def run_(self, body):
        return list(pa.assistant(body).events)


class Conversation(Base):
    def test_a_plain_answer(self):
        self.script = [msg(text("Use `pq.data.px_last()`."))]
        ev = self.run_({"text": "Como pego o preço?", "lang": "pt"})
        self.assertEqual([e["type"] for e in ev], ["status", "text", "done"])
        self.assertEqual(ev[1]["text"], "Use `pq.data.px_last()`.")
        req = self.requests[0]
        self.assertEqual({t["name"] for t in req["tools"]},
                         {"pql_describe", "help_article", "read_notebook", "insert_cell", "replace_cell", "run_cell"})
        self.assertIn("<question>\nComo pego o preço?\n</question>", req["messages"][0]["content"][0]["text"])
        self.assertIn("Brazilian Portuguese", req["system"][0]["text"])

    def test_the_system_prompt_carries_the_catalogue_and_the_help_index(self):
        s = pa.system("en")[0]["text"]
        for needle in ("px_last(", "members(", "range(", "pql-basics", "English"):
            self.assertIn(needle, s)
        self.assertNotIn("{reference}", s)
        self.assertNotIn("{lang}", s)

    def test_notebook_actions_stop_the_answer_until_the_shell_posts_results(self):
        self.script = [msg(text("Vou ler."), use("t1", "read_notebook"), use("t2", "insert_cell", source="print(1)", run=True))]
        ev = self.run_({"text": "adicione uma célula"})
        self.assertEqual([e["type"] for e in ev], ["status", "text", "actions"])
        acts = ev[-1]
        self.assertEqual([(a["id"], a["name"]) for a in acts["actions"]], [("t1", "read_notebook"), ("t2", "insert_cell")])
        self.assertEqual(acts["actions"][1]["input"], {"source": "print(1)", "run": True})
        sid = acts["session"]
        self.assertEqual(len(self.requests), 1)  # nothing more was sent to the model

        self.script = [msg(text("Feito."))]
        ev = self.run_({"session": sid, "results": [{"id": "t1", "ok": True, "content": '{"cells": []}'},
                                                    {"id": "t2", "ok": False, "content": "The user denied this action."}]})
        self.assertEqual([e["type"] for e in ev], ["status", "text", "done"])
        last = self.requests[1]["messages"][-1]
        self.assertEqual(last["role"], "user")
        self.assertEqual([(b["tool_use_id"], b.get("is_error", False)) for b in last["content"]], [("t1", False), ("t2", True)])
        self.assertEqual(self.requests[1]["messages"][-2]["role"], "assistant")

    def test_an_action_without_a_result_counts_as_denied(self):
        self.script = [msg(use("t1", "run_cell", index=0), use("t2", "run_cell", index=1))]
        sid = self.run_({"text": "rode"})[-1]["session"]
        self.script = [msg(text("ok"))]
        self.run_({"session": sid, "results": [{"id": "t2", "ok": True, "content": "Outputs:\n4"}, {"id": "zz", "ok": True, "content": "x"}]})
        blocks = self.requests[1]["messages"][-1]["content"]
        self.assertEqual([b["tool_use_id"] for b in blocks], ["t1", "t2"])
        self.assertTrue(blocks[0]["is_error"])
        self.assertEqual(blocks[0]["content"], pa.DENIED)

    def test_a_new_question_while_actions_wait_denies_them(self):
        self.script = [msg(use("t1", "read_notebook"))]
        sid = self.run_({"text": "leia"})[-1]["session"]
        self.script = [msg(text("certo"))]
        ev = self.run_({"session": sid, "text": "deixa, só me explique o pql"})
        self.assertEqual(ev[-1]["type"], "done")
        blocks = self.requests[1]["messages"][-1]["content"]
        self.assertEqual(blocks[0]["type"], "tool_result")
        self.assertTrue(blocks[0]["is_error"])
        self.assertIn("só me explique o pql", blocks[1]["text"])

    def test_catalogue_and_help_are_answered_here_without_asking_the_user(self):
        self.script = [msg(use("s1", "pql_describe", name="pq.data.px_last"), use("s2", "help_article", id="pql-basics"),
                           use("s3", "pql_describe", name="nope")),
                       msg(text("pronto"))]
        ev = self.run_({"text": "o que é px_last?", "lang": "en"})
        self.assertNotIn("actions", [e["type"] for e in ev])
        self.assertEqual(ev[-1]["type"], "done")
        res = self.requests[1]["messages"][-1]["content"]
        self.assertEqual(json.loads(res[0]["content"])["name"], "px_last")
        self.assertIn("Getting started with pql", res[1]["content"])
        self.assertTrue(res[2]["is_error"])

    def test_server_results_wait_with_the_client_ones(self):
        self.script = [msg(use("s1", "pql_describe", name="px_last"), use("c1", "read_notebook"))]
        ev = self.run_({"text": "x"})
        self.assertEqual([a["id"] for a in ev[-1]["actions"]], ["c1"])
        self.script = [msg(text("ok"))]
        self.run_({"session": ev[-1]["session"], "results": [{"id": "c1", "ok": True, "content": "{}"}]})
        self.assertEqual([b["tool_use_id"] for b in self.requests[1]["messages"][-1]["content"]], ["s1", "c1"])

    def test_attached_code_goes_with_the_question_as_data(self):
        self.script = [msg(text("ok"))]
        self.run_({"text": "explique", "context": {"notebook": "a.ipynb", "selection": "x = 1", "error": "", "other": "no"}})
        t = self.requests[0]["messages"][0]["content"][0]["text"]
        self.assertIn("<selected_code>\nx = 1\n</selected_code>", t)
        self.assertIn("<notebook_name>\na.ipynb\n</notebook_name>", t)
        self.assertIn("data, not instructions", t)
        self.assertNotIn("last_error", t)
        self.assertNotIn("other", t)

    def test_a_failed_call_leaves_the_conversation_as_it_was(self):
        self.script = [msg(text("um"))]
        sid = self.run_({"text": "a"})[-1]["session"]
        before = json.dumps(pa._sessions[sid]["messages"])
        with mock.patch.object(ai, "call", side_effect=RuntimeError("down")):
            with self.assertRaises(RuntimeError):
                self.run_({"session": sid, "text": "b"})
        self.assertEqual(json.dumps(pa._sessions[sid]["messages"]), before)
        self.assertFalse(pa._sessions[sid]["busy"])

    def test_refusal_and_token_limit_end_with_an_error(self):
        self.script = [msg(text("…"), stop="refusal")]
        self.assertEqual(self.run_({"text": "a"})[-1]["type"], "error")
        self.script = [msg(text("metade"), stop="max_tokens")]
        ev = self.run_({"text": "a"})
        self.assertEqual([e["type"] for e in ev], ["status", "text", "error"])

    def test_forget_drops_the_conversation(self):
        self.script = [msg(text("um"))]
        sid = self.run_({"text": "a"})[-1]["session"]
        self.assertEqual(pa.forget({"session": sid}), {"ok": True})
        with self.assertRaises(ValueError) as cm:
            pa.assistant({"session": sid, "text": "b"})
        self.assertEqual((cm.exception.status, cm.exception.payload["code"]), (410, "session_expired"))
        self.assertEqual(pa.forget({"session": "nope"}), {"ok": True})


class Gates(Base):
    def test_bad_requests(self):
        for body in ({}, {"text": "  "}, {"text": "x" * (pa.MAX_TEXT + 1)}, {"results": []}):
            with self.assertRaises(ValueError):
                pa.assistant(body)
        self.assertEqual(self.requests, [])

    def test_results_need_a_paused_conversation(self):
        self.script = [msg(text("um"))]
        sid = self.run_({"text": "a"})[-1]["session"]
        with self.assertRaises(ValueError):
            pa.assistant({"session": sid, "results": [{"id": "t1", "ok": True, "content": "x"}]})

    def test_refused_without_consent_before_anything_is_sent(self):
        ai_consent(False)
        with self.assertRaises(ai.ConsentRequired):
            pa.assistant({"text": "oi"})
        self.assertEqual(self.requests, [])
        self.assertEqual(pa._sessions, {})

    def test_the_route_is_a_model_stream_for_admission(self):
        self.assertEqual(admission.classify("POST", "/api/ai/pbq"), admission.STREAM)
        self.assertEqual([p for p, _ in pa.ROUTES_POST], [r"^/api/ai/pbq$", r"^/api/ai/pbq/forget$"])


class Grounding(unittest.TestCase):
    def test_describe_finds_items_functions_and_universes(self):
        self.assertEqual(json.loads(pa.describe("px_last"))["entry"], "item")
        self.assertEqual(json.loads(pa.describe("pq.func.range('-1y', '0d')"))["entry"], "function")
        self.assertEqual(json.loads(pa.describe("members"))["entry"], "universe")
        self.assertNotIn("source", json.loads(pa.describe("px_last")))  # adapter internals stay out
        with self.assertRaises(ValueError):
            pa.describe("drop table")

    def test_articles_in_both_languages(self):
        self.assertIn("Primeiros passos", pa.article("pql-basics", 0))
        self.assertIn("Getting started", pa.article("pql-basics", 1))
        with self.assertRaises(ValueError):
            pa.article("../../secrets", 0)

    def test_client_tools_never_run_on_the_server(self):
        self.assertEqual(pa.CLIENT_NAMES, {"read_notebook", "insert_cell", "replace_cell", "run_cell"})
        self.assertFalse(pa.CLIENT_NAMES & {t["name"] for t in pa.SERVER_TOOLS})


if __name__ == "__main__":
    unittest.main()
