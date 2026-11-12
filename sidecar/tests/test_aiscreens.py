"""AI screens (AF-4, docs/ai-screens.md): open_workspace validation and its draft resolution in the scripted ASK loop,
the draft data route, and "Ask AI about this panel" screen attachments (no network: routes and the model are fakes)."""

from _isolation import TMP as _TMP  # noqa: F401

import json
import unittest
from unittest import mock

from personalbb_worker import ai, ai_exposure, aipanels, app, store

from test_ai_charts import text_and_tools
from test_ai_cite import text_turn, tool_turn
from test_aipanels import CALLS, patched_routes, spec

FUNCS = [
    {"name": "CHART", "title": "Gráfico de preços", "line": "Gráfico", "sec": True},
    {"name": "GARCH", "title": "Volatilidade GARCH", "line": "GARCH(1,1)", "sec": True},
    {"name": "FIN", "title": "Demonstrações", "line": "DRE, balanço", "sec": True},
    {"name": "NEWS", "title": "Notícias", "line": "Manchetes"},
    {"name": "AIP", "title": "Painéis de IA", "line": "Painéis salvos"},
    {"name": "ASK", "title": "Assistente", "line": "Assistente"},
    {"name": "RTN", "title": "Rotinas", "line": "Rotinas"},
]
NAMES = {"CHART", "GARCH", "FIN", "NEWS", "AIP", "ASK", "RTN"}
HEX = r"^[0-9a-f]{16}$"


def ws(*panels, **kw):
    return {"name": "PETR4 — mesa de resultados", "why": "resultado do 3T", "panels": list(panels), **kw}


class PlanTest(unittest.TestCase):
    def test_good(self):
        p = ai.plan_workspace(ws({"command": "petr4 chart 1y", "group": "a"}, {"command": "PETR4 FIN A", "group": "A"},
                                 {"draft": True, "group": "A"}, {"command": "AIP 0123456789abcdef"}, {"command": "NEWS"}),
                              NAMES)
        self.assertEqual((p["kind"], p["name"], p["why"], p["layout"]),
                         ("open_workspace", "PETR4 — mesa de resultados", "resultado do 3T", "auto"))
        self.assertEqual(p["panels"][0], {"command": "PETR4 CHART 1Y", "group": "A"})
        self.assertEqual(p["panels"][2], {"command": None, "draft": True, "group": "A"})
        self.assertEqual(p["panels"][4], {"command": "NEWS"})  # no group: no key
        self.assertEqual(p["commands"][3], "AIP 0123456789ABCDEF")  # clean_command upper-cases (the UI lower-cases ids)
        self.assertEqual(ai.plan_workspace(ws({"command": "NEWS"}, layout="2x2"), NAMES)["layout"], "2x2")
        long = ai.plan_workspace({"name": "x" * 60, "why": "y" * 300, "panels": [{"command": "NEWS"}]}, NAMES)
        self.assertEqual((len(long["name"]), len(long["why"])), (40, 160))  # clipped like other model text
        self.assertEqual(ai.plan_workspace({"name": "a\x00b", "why": "", "panels": [{"command": "NEWS"}]}, NAMES)["name"], "ab")

    def test_bad(self):
        cmd = {"command": "PETR4 CHART"}
        bad = [
            (ws({"command": "PETR4 ASK"}), "ASK"),
            (ws({"command": "RTN RUN x"}), "RTN"),
            (ws({"command": "LAYOUT 2X2"}), "shell"),
            (ws({"command": "PETR4 FOO"}), "nenhuma função conhecida"),
            (ws(*[cmd] * 9), "no máximo 8"),
            (ws(), "panels deve ser"),
            (ws({"draft": True}, {"draft": True}), "no máximo 1 painel draft"),
            (ws({**cmd, "group": "G"}), "group deve ser"),
            (ws(cmd, layout="3x3"), "layout deve ser"),
            (ws({**cmd, "draft": True}), "exatamente um"),
            (ws({}), "exatamente um"),
            (ws({"draft": False}), "draft só aceita true"),
            (ws({**cmd, "x": 1}), "campos desconhecidos"),
            (ws({"command": "AIP DRAFT 0123456789abcdef 0123456789abcdef"}), "draft: true"),
            ({**ws(cmd), "name": ""}, "name é obrigatório"),
            ({**ws(cmd), "html": "<b>"}, "campos desconhecidos"),
            ("x", "objeto"),
        ]
        for inp, word in bad:
            with self.assertRaises(ValueError, msg=str(inp)[:80]) as cm:
                ai.plan_workspace(inp, NAMES)
            self.assertIn(word, str(cm.exception), inp)
        with self.assertRaises(ValueError) as cm:  # every problem at once
            ai.plan_workspace({**ws({"command": "PETR4 FOO"}, {**cmd, "group": "Z"}), "name": "", "layout": "x"}, NAMES)
        for word in ("name", "layout", "painel 1", "painel 2"):
            self.assertIn(word, str(cm.exception))

    def test_draft_resolution(self):
        plan = ai.plan_workspace(ws(dict(command="NEWS"), {"draft": True, "group": "B"}), NAMES)
        out = ai.workspace_with_draft(plan, "0123456789abcdef", "89abcdef01234567")
        self.assertEqual(out["panels"][1], {"command": "AIP DRAFT 0123456789abcdef 89abcdef01234567", "draft": True, "group": "B"})
        self.assertEqual(out["commands"], ["NEWS", "AIP DRAFT 0123456789abcdef 89abcdef01234567"])
        with self.assertRaises(ValueError) as cm:
            ai.workspace_with_draft(plan, "0123456789abcdef", None)
        self.assertIn("build_panel", str(cm.exception))
        plain = ai.plan_workspace(ws({"command": "NEWS"}), NAMES)
        self.assertIs(ai.workspace_with_draft(plain, "0123456789abcdef", None), plain)
        turns = [{"outputs": [{"kind": "panel", "draft": "1" * 16}]}, {"outputs": [{"kind": "chart"}]},
                 {"outputs": [{"kind": "panel", "draft": "2" * 16}, {"kind": "panel", "draft": "bad"}]}, {}]
        self.assertEqual(ai.latest_draft(turns), "2" * 16)
        self.assertIsNone(ai.latest_draft([{"outputs": [{"kind": "table"}]}]))

    def test_tool_definition(self):
        tool = next(t for t in ai.TOOLS if t["name"] == "open_workspace")
        sch = tool["input_schema"]
        self.assertEqual(sch["required"], ["name", "why", "panels"])
        self.assertEqual(sch["properties"]["panels"]["maxItems"], ai.MAX_WORKSPACE_PANELS)
        self.assertEqual(sch["properties"]["layout"]["enum"], list(ai.WORKSPACE_LAYOUTS))
        self.assertIn("build_panel", tool["description"])
        self.assertIn("open_workspace", ai.ACTION_TOOLS)
        self.assertIn("open_workspace", ai.NO_CITE)
        self.assertIn("open_workspace", ai.clean_pin(["open_workspace"]))
        self.assertIn("open_workspace", ai.SYSTEM)
        json.dumps(ai.TOOLS)


class AskTest(unittest.TestCase):
    def setUp(self):
        CALLS.clear()
        ai._db().execute("DELETE FROM ai_usage")
        ai._db().commit()
        store.kv_set("ai:settings", json.dumps({}))
        self.patches = patched_routes() + [
            mock.patch.object(ai.secrets, "get", side_effect=lambda n: "test-key" if n == ai.KEY_NAME else None),
            mock.patch.object(ai, "_catalogue", return_value="- /api/x")]
        for p in self.patches:
            p.start()

    def tearDown(self):
        for p in self.patches:
            p.stop()
        store.kv_set("ai:settings", json.dumps({}))

    def _run(self, turns, body):
        sent = []

        def fake_open(url, source, headers=None, json_body=None, timeout=600):
            sent.append(json.loads(json.dumps(json_body)))
            return turns.pop(0)  # an extra model call would pop from an empty list and fail the test

        with mock.patch.object(ai, "open_stream", side_effect=fake_open):
            events = list(ai.ask({"functions": FUNCS, **body}).events)
        return events, sent

    def test_same_response_draft_and_stored_action(self):
        # open_workspace comes BEFORE build_panel in the response: the workspace still gets this answer's draft.
        w = ws({"command": "PETR4 CHART 1Y", "group": "A"}, {"command": "PETR4 FIN A", "group": "A"},
               {"draft": True, "group": "A"})
        turns = [text_and_tools("Montei a mesa de resultados da PETR4.",
                                [("w1", "open_workspace", w), ("p1", "build_panel", {"spec": spec()})])]
        events, sent = self._run(turns, {"text": "monte uma mesa de resultados da PETR4"})
        self.assertEqual(len(sent), 1)  # text + accepted panel + accepted workspace: no second model call
        panel = next(e for e in events if e["type"] == "panel")
        act = next(e for e in events if e["type"] == "action")
        cid = events[0]["id"]
        draft_cmd = f"AIP DRAFT {cid} {panel['draft']}"
        self.assertEqual(act, {
            "type": "action", "id": "w1", "kind": "open_workspace", "name": "PETR4 — mesa de resultados",
            "why": "resultado do 3T", "layout": "auto",
            "panels": [{"command": "PETR4 CHART 1Y", "group": "A"}, {"command": "PETR4 FIN A", "group": "A"},
                       {"command": draft_cmd, "draft": True, "group": "A"}],
            "commands": ["PETR4 CHART 1Y", "PETR4 FIN A", draft_cmd], "auto": True})
        types = [e["type"] for e in events]
        self.assertLess(types.index("panel"), types.index("action"))
        res = next(e for e in events if e["type"] == "tool_result" and e["id"] == "w1")
        self.assertEqual((res["ok"], res["commands"]), (True, act["commands"]))
        self.assertEqual([e.get("n") for e in events if e["type"] == "tool"], [None, None])  # not a citation
        turn = ai.conversation({}, cid)["transcript"][-1]
        self.assertEqual(turn["actions"], [{k: v for k, v in act.items() if k != "type"}])
        # the draft route draws it from the stored conversation
        with mock.patch.object(ai, "settings", return_value={**ai.settings(), "allow_portfolio": False}):
            data = aipanels.draft_data({"sec": "VALE3"}, cid, panel["draft"])
        self.assertEqual((data["panel"]["draft"], data["panel"]["conv"], data["panel"]["id"], data["panel"]["saved"]),
                         (panel["draft"], cid, None, False))
        self.assertEqual(data["panel"]["security"], "VALE3")  # other security
        self.assertEqual(data["blocks"]["chart"], {"command": "VALE3 CHART 1Y"})
        self.assertEqual(data["spec"]["title"], "{SEC} — vol e proventos")
        same = aipanels.draft_data({}, cid, panel["draft"])
        self.assertEqual(same["panel"]["security"], "PETR4")
        # gone: unknown draft, then the conversation deleted → 404 {error}
        for args in ((cid, "f" * 16), ("e" * 16, panel["draft"]), ("../x", panel["draft"])):
            with self.assertRaises(aipanels.Gone) as cm:
                aipanels.draft_data({}, *args)
            self.assertEqual(cm.exception.status, 404)
            self.assertIn("error", cm.exception.payload)
        ai.delete_conversation({}, cid)
        with self.assertRaises(LookupError) as cm:
            aipanels.draft_data({}, cid, panel["draft"])
        self.assertEqual((cm.exception.status, list(cm.exception.payload)), (404, ["error"]))
        self.assertIn("conversa", cm.exception.payload["error"])

    def test_draft_from_earlier_answer_and_missing_draft(self):
        # no draft anywhere yet: rejected, the model hears why; the slot is free for a corrected call
        turns = [tool_turn([("w1", "open_workspace", ws({"command": "NEWS"}, {"draft": True}))]),
                 tool_turn([("w2", "open_workspace", ws({"command": "NEWS"}))]),
                 text_turn("Abri as notícias.")]
        events, sent = self._run(turns, {"text": "mesa de notícias"})
        err = sent[1]["messages"][-1]["content"][0]
        self.assertTrue(err["is_error"])
        self.assertIn("não há painel montado com build_panel", err["content"])
        acts = [e for e in events if e["type"] == "action"]
        self.assertEqual([a["id"] for a in acts], ["w2"])
        cid = events[0]["id"]
        # an earlier answer built the panel: a later answer's {draft: true} names it
        e1, _ = self._run([text_and_tools("Painel pronto.", [("p1", "build_panel", {"spec": spec()})])],
                          {"text": "painel de vol", "conv_id": cid})
        draft = next(e for e in e1 if e["type"] == "panel")["draft"]
        e2, s2 = self._run([text_and_tools("Mesa criada.", [("w3", "open_workspace", ws({"draft": True}, layout="cols"))])],
                           {"text": "agora uma mesa com ele", "conv_id": cid})
        act = next(e for e in e2 if e["type"] == "action")
        self.assertEqual(act["commands"], [f"AIP DRAFT {cid} {draft}"])
        self.assertEqual(act["layout"], "cols")
        self.assertEqual(len(s2), 1)

    def test_rejected_panel_rejects_draft_workspace(self):
        bad = spec(blocks=[{"id": "t", "type": "table", "source": {"route": "/api/div/{SEC}", "rows": "nope"},
                            "columns": [{"key": "value", "type": "number"}]}])
        turns = [text_and_tools("Montando.", [("p1", "build_panel", {"spec": bad}),
                                              ("w1", "open_workspace", ws({"draft": True}))]),
                 text_turn("Não deu.")]
        events, sent = self._run(turns, {"text": "mesa"})
        self.assertEqual(len(sent), 2)  # rejected: back to the model
        res = {r["tool_use_id"]: r for r in sent[1]["messages"][-1]["content"]}
        self.assertTrue(res["p1"]["is_error"] and res["w1"]["is_error"])
        self.assertIn("build_panel desta resposta foi rejeitado", res["w1"]["content"])
        self.assertFalse([e for e in events if e["type"] == "action"])

    def test_one_workspace_per_answer_and_action_cap(self):
        turns = [tool_turn([("w1", "open_workspace", ws({"command": "NEWS"})),
                            ("w2", "open_workspace", ws({"command": "PETR4 CHART"})),
                            ("o1", "open_panel", {"command": "PETR4 GARCH", "why": "x"}),
                            ("o2", "open_panel", {"command": "PETR4 FIN", "why": "x"}),
                            ("o3", "open_panel", {"command": "NEWS", "why": "x"})]),
                 text_turn("ok")]
        events, sent = self._run(turns, {"text": "duas mesas"})
        self.assertEqual([a["id"] for a in events if a["type"] == "action"], ["o1", "o2", "w1"])  # w1 emitted last
        res = {r["tool_use_id"]: r for r in sent[1]["messages"][-1]["content"]}
        self.assertIn("1 workspace por resposta", res["w2"]["content"])
        self.assertIn("limite de 3", res["o3"]["content"])  # the workspace took an action slot
        self.assertEqual([r["tool_use_id"] for r in sent[1]["messages"][-1]["content"]], ["w1", "w2", "o1", "o2", "o3"])

    def test_bad_input_goes_back(self):
        turns = [tool_turn([("w1", "open_workspace", ws({"command": "PETR4 ASK"}, {"command": "RTN RUN x"}))]),
                 text_turn("ok")]
        events, sent = self._run(turns, {"text": "mesa"})
        err = sent[1]["messages"][-1]["content"][0]
        self.assertTrue(err["is_error"])
        self.assertIn("ASK", err["content"])
        self.assertIn("RTN", err["content"])
        self.assertFalse([e for e in events if e["type"] == "action"])
        self.assertFalse(next(e for e in events if e["type"] == "tool_result")["ok"])

    def test_auto_actions_off(self):
        ai.save_settings({"auto_actions": False})
        turns = [text_and_tools("Mesa pronta.", [("w1", "open_workspace", ws({"command": "NEWS"}))])]
        events, sent = self._run(turns, {"text": "mesa"})
        act = next(e for e in events if e["type"] == "action")
        self.assertFalse(act["auto"])
        self.assertEqual(len(sent), 1)
        res = ai._load_conv(events[0]["id"])["messages"][-1]["content"][0]
        self.assertIn("auto-run is off", res["content"])
        turn = ai.conversation({}, events[0]["id"])["transcript"][-1]
        self.assertFalse(turn["actions"][0]["auto"])

    def test_pinned_step(self):
        turns = [tool_turn([("w1", "open_workspace", ws({"command": "NEWS"}))]), text_turn("ok")]
        events, sent = self._run(turns, {"text": "mesa", "pin_tools": ["api_get"]})
        self.assertIn("fixou as ferramentas", sent[1]["messages"][-1]["content"][0]["content"])
        self.assertFalse([e for e in events if e["type"] == "action"])


class DraftRouteTest(unittest.TestCase):
    def test_never_class_and_registered(self):
        pat = r"^/api/aipanel/draft/([0-9a-f]{16})/([0-9a-f]{16})/data$"
        self.assertEqual(ai_exposure.route_class(pat), ai_exposure.NEVER)
        self.assertIn(pat, [p for p, _ in app.ROUTES_GET])
        self.assertIsNotNone(ai.route_allowed("/api/aipanel/draft/0123456789abcdef/89abcdef01234567/data", {}, True))


class ScreenAttachTest(unittest.TestCase):
    PANELS = [{"slot": 1, "fn": "CHART", "security": "PETR4", "tails": ["1Y"]},
              {"slot": 2, "hidden": "personal"}, {"slot": 3, "hidden": "system"},
              {"slot": 4, "fn": "GARCH", "security": "VALE3"}, {"slot": 5, "fn": "NEWS"}]

    def test_attachments(self):
        att = ai._attachments({"panels": self.PANELS, "attach": [
            {"kind": "screen", "slot": 1}, {"kind": "screen", "slot": 9}, {"kind": "screen", "slot": "1"},
            {"kind": "screen", "slot": True}, {"kind": "screen", "slot": 1}, {"kind": "screen", "slot": 2},
            {"kind": "screen", "slot": 4}, {"kind": "screen", "slot": 5}, {"kind": "security", "id": "ITUB4"}]})
        self.assertEqual([(a["kind"], a.get("slot")) for a in att],
                         [("screen", 1), ("screen", 2), ("screen", 4), ("security", None)])  # ≤ 3, known slots only
        self.assertEqual(ai._attachments({"attach": [{"kind": "screen", "slot": 1}]}), [])  # no panel list: dropped

    def test_context_line(self):
        line = ai._context_line({"panels": self.PANELS, "attach": [
            {"kind": "screen", "slot": 1}, {"kind": "screen", "slot": 2}, {"kind": "screen", "slot": 3}]})
        self.assertIn("painel 1 da tela (PETR4 CHART 1Y) — a pergunta é sobre este painel; leia-o com read_panel(slot=1)", line)
        self.assertIn("painel 2 da tela — painel pessoal oculto, não disponível para a IA", line)
        self.assertIn("ASK → Ajustes", line)
        self.assertIn("painel 3 da tela — painel do sistema oculto", line)
        self.assertNotIn("read_panel(slot=2)", line)

    def test_in_ask_uses_sanitised_list(self):
        # the raw panel 2 shows the ledger (personal); without the opt-in the screen attachment only says it is hidden
        raw = [{"slot": 1, "fn": "chart", "security": "PETR4", "tails": ["1Y"]},
               {"slot": 2, "fn": "PORT", "security": "", "tails": []}]
        ai._db().execute("DELETE FROM ai_usage")
        ai._db().commit()
        store.kv_set("ai:settings", json.dumps({}))
        sent = []

        def fake_open(url, source, headers=None, json_body=None, timeout=600):
            sent.append(json.loads(json.dumps(json_body)))
            return text_turn("ok")

        with mock.patch.object(ai.secrets, "get", side_effect=lambda n: "test-key" if n == ai.KEY_NAME else None), \
                mock.patch.object(ai, "_catalogue", return_value="- /api/x"), \
                mock.patch.object(ai, "open_stream", side_effect=fake_open):
            list(ai.ask({"text": "o que mostram?", "ctx": {"panels": raw, "attach": [
                {"kind": "screen", "slot": 1}, {"kind": "screen", "slot": 2}, {"kind": "screen", "slot": 7}]}}).events)
        first = sent[0]["messages"][0]["content"][0]["text"]
        self.assertIn("leia-o com read_panel(slot=1)", first)
        self.assertIn("painel 2 da tela — painel pessoal oculto", first)
        self.assertNotIn("painel 7", first)


if __name__ == "__main__":
    unittest.main()
