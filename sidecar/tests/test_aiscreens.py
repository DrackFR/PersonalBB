"""AI screens (AF-4, docs/ai-screens.md): open_workspace validation and its draft resolution in the scripted ASK loop,
the draft data route, and "Ask AI about this panel" screen attachments (no network: routes and the model are fakes)."""

from _isolation import TMP as _TMP, ai_consent  # noqa: F401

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
        self._consent = store.kv_get(ai.CONSENT_KEY)
        ai_consent()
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
        store.kv_set(ai.CONSENT_KEY, self._consent if self._consent is not None else "null")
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


CUR_WS = {"ws_id": "ws-earn", "name": "Minha mesa", "version": 3, "layout": "auto",
          "panels": [{"uid": "a", "command": "PETR4 CHART 3M", "group": "A"}, {"uid": "b", "command": "LEDGER"}]}


def edit(*ops, base=3, **kw):
    return {"patch": {"base_version": base, "ops": list(ops)}, **kw}


class EditWorkspaceTest(AskTest):
    """PBB-10: edit_workspace previews a patch on the client's workspace; never auto, never stored."""

    def test_preview_action_context_and_transcript(self):
        inp = edit({"op": "add_panel", "command": "petr4 fin a", "group": "A"}, {"op": "remove_panel", "uid": "b"},
                   name="Mesa + FIN", why="adicionar demonstrações")
        turns = [tool_turn([("e1", "edit_workspace", inp)]), text_turn("Prévia pronta.")]
        events, sent = self._run(turns, {"text": "adicione o FIN e tire o ledger", "ctx": {"workspace": CUR_WS}})
        self.assertEqual(len(sent), 2)
        act = next(e for e in events if e["type"] == "action")
        self.assertEqual((act["kind"], act["auto"], act["requires_confirmation"], act["workspace_id"], act["name"],
                          act["base_version"], act["conflict"], act["why"]),
                         ("edit_workspace", False, True, "ws-earn", "Mesa + FIN", 3, False, "adicionar demonstrações"))
        self.assertEqual([o["op"] for o in act["patch"]["ops"]], ["add_panel", "remove_panel"])
        self.assertEqual(act["patch"]["ops"][0]["command"], "PETR4 FIN A")
        self.assertNotIn("sig", act["patch"])
        self.assertEqual(len(act["preview"]), 2)
        self.assertNotIn("workspace", act)  # the UI applies it to its own current workspace
        # the model saw the workspace (uids, version), the personal panel hidden and no user-written name
        q = sent[0]["messages"][-1]["content"][0]["text"]
        self.assertIn("<workspace_atual>id ws-earn · versão 3 · layout auto", q)
        self.assertIn("- uid a · PETR4 CHART 3M · grupo A", q)
        self.assertIn("- uid b · painel pessoal oculto", q)
        self.assertNotIn("LEDGER", q)
        self.assertNotIn("Minha mesa", q)
        res = sent[1]["messages"][-1]["content"][0]
        self.assertFalse(res.get("is_error"))
        self.assertIn("nothing changed yet", res["content"])
        tool_ev = next(e for e in events if e["type"] == "tool" and e["name"] == "edit_workspace")
        self.assertNotIn("n", tool_ev)
        conv = ai.conversation({}, events[0]["id"])
        user = [t for t in conv["transcript"] if t["role"] == "user"][-1]
        self.assertEqual(user["ctx"]["workspace"], {"ws_id": "ws-earn", "name": "Minha mesa", "version": 3})
        self.assertEqual(conv["transcript"][-1]["actions"], [{k: v for k, v in act.items() if k != "type"}])

    def test_name_and_personal_panels_with_the_opt_in(self):
        store.kv_set("ai:settings", json.dumps({"allow_portfolio": True}))
        _, sent = self._run([text_turn("Ok.")], {"text": "oi", "ctx": {"workspace": CUR_WS}})
        q = sent[0]["messages"][-1]["content"][0]["text"]
        self.assertIn("nome Minha mesa", q)
        self.assertIn("- uid b · LEDGER", q)

    def test_refusals_go_back_to_the_model(self):
        cases = [
            ({"text": "x", "ctx": {"workspace": CUR_WS}}, edit({"op": "remove_panel", "uid": "a"}, base=2), "desatualizada"),
            ({"text": "x"}, edit({"op": "remove_panel", "uid": "a"}), "não há workspace atual"),
            ({"text": "x", "ctx": {"workspace": CUR_WS}}, edit({"op": "add_panel", "command": "PETR4 ASK"}), "ASK"),
            ({"text": "x", "ctx": {"workspace": CUR_WS}}, edit({"op": "remove_panel", "uid": "zz"}), "zz"),
            ({"text": "x", "ctx": {"workspace": CUR_WS}}, {"patch": {"base_version": 3, "ops": []}}, "ops"),
            ({"text": "x", "ctx": {"workspace": CUR_WS}}, {**edit({"op": "set_layout", "layout": "2x2"}), "html": 1},
             "campos desconhecidos"),
            ({"text": "x", "ctx": {"workspace": "not-an-object"}}, edit({"op": "set_layout", "layout": "2x2"}),
             "não há workspace atual"),
        ]
        for body, inp, word in cases:
            turns = [tool_turn([("e1", "edit_workspace", inp)]), text_turn("Não deu.")]
            events, sent = self._run(turns, body)
            self.assertFalse([e for e in events if e["type"] == "action"], word)
            res = sent[1]["messages"][-1]["content"][0]
            self.assertTrue(res["is_error"], word)
            self.assertIn(word, res["content"])

    def test_one_edit_per_answer_and_signed_patch_ignored(self):
        a = edit({"op": "set_layout", "layout": "2x2"})
        signed = {"patch": {**a["patch"], "sig": "0" * 64}}
        turns = [tool_turn([("e1", "edit_workspace", signed), ("e2", "edit_workspace", a)]), text_turn("Ok.")]
        events, sent = self._run(turns, {"text": "x", "ctx": {"workspace": CUR_WS}})
        acts = [e for e in events if e["type"] == "action"]
        self.assertEqual([x["id"] for x in acts], ["e1"])
        self.assertNotIn("sig", acts[0]["patch"])
        res = {r["tool_use_id"]: r for r in sent[1]["messages"][-1]["content"]}
        self.assertIn("limite de 1 edição", res["e2"]["content"])

    def test_headless_has_no_screen_or_review_tools(self):
        sent = []

        def fake_open(url, source, headers=None, json_body=None, timeout=600):
            sent.append(json.loads(json.dumps(json_body)))
            return text_turn("Ok.")

        with mock.patch.object(ai, "open_stream", side_effect=fake_open):
            list(ai.ask_headless({"text": "oi", "ctx": {"workspace": CUR_WS}}).events)
        names = {t["name"] for t in sent[0]["tools"]}
        self.assertFalse(names & ai.HEADLESS_OFF)
        self.assertIn("find_capabilities", names)
        self.assertNotIn("workspace_atual", sent[0]["messages"][-1]["content"][0]["text"])


class PlanTraceTest(AskTest):
    """PBB-01 / PBB-05: the additive plan event and the content-free telemetry of one question."""

    def test_plan_event_run_id_and_trace(self):
        from personalbb_worker import aitrace
        turns = [tool_turn([("q1", "run_sql", {"sql": "SELECT 1 AS one"}),
                            ("c1", "find_capabilities", {"query": "curva de juros DI"})]),
                 text_turn("Um [T1].")]
        events, sent = self._run(turns, {"text": "analise a PETR4 para mim", "ctx": {"security": "PETR4"}})
        conv = events[0]
        self.assertEqual(conv["type"], "conv")
        self.assertRegex(conv["run_id"], HEX)
        plan = next(e for e in events if e["type"] == "plan")
        self.assertEqual(plan["run_id"], conv["run_id"])
        self.assertEqual(plan["plan"]["flow"], "company_analysis")
        self.assertIn("PETR4", plan["plan"]["assets"])
        self.assertFalse(plan["plan"]["allow_portfolio"])
        self.assertNotIn("plan", json.dumps(sent[0]["messages"]))  # the model does not see the plan
        rows = aitrace.events(run_id=conv["run_id"])
        phases = [r["phase"] for r in reversed(rows)]
        self.assertEqual(phases[:2], ["task_start", "plan_built"])
        for ph in ("tools_selected", "first_useful", "task_finish"):
            self.assertIn(ph, phases)
        self.assertEqual(phases[-1], "task_finish")
        fin = rows[0]
        self.assertEqual((fin["status"], fin["flow"]), ("success", "company_analysis"))
        self.assertIsNotNone(fin["model_ms"])
        self.assertEqual(fin["meta"]["mode"], "normal")
        sel = next(r for r in rows if r["phase"] == "tools_selected")
        self.assertEqual(sel["tools"], ["run_sql", "find_capabilities"])
        dump = json.dumps(rows, ensure_ascii=False)
        for secret in ("PETR4", "petr4", "analise", "SELECT", "curva", "Um [T1]", "test-key"):
            self.assertNotIn(secret, dump)
        # find_capabilities: no citation number, public lookup
        cap_ev = next(e for e in events if e["type"] == "tool" and e["name"] == "find_capabilities")
        self.assertNotIn("n", cap_ev)
        res = next(r for r in sent[1]["messages"][-1]["content"] if r["tool_use_id"] == "c1")
        self.assertFalse(res.get("is_error"))
        self.assertIn("route_template", res["content"])

    def test_trace_failures_never_break_ask(self):
        from personalbb_worker import aitrace
        with mock.patch.object(aitrace, "record_event", side_effect=RuntimeError("disk full")), \
                mock.patch("personalbb_worker.aiplan.build_plan", side_effect=RuntimeError("planner down")):
            events, _ = self._run([text_turn("Oi.")], {"text": "oi"})
        self.assertEqual(events[-1]["type"], "done")
        self.assertFalse([e for e in events if e["type"] == "plan"])
        self.assertEqual("".join(e["delta"] for e in events if e["type"] == "text"), "Oi.")

    def test_cancel_is_traced(self):
        from personalbb_worker import aitrace
        with mock.patch.object(ai, "open_stream", side_effect=lambda *a, **k: text_turn("Oi.")):
            gen = ai.ask({"functions": FUNCS, "text": "oi"}).events
            first = next(gen)
            for ev in gen:
                if ev["type"] == "text":
                    break
            gen.close()  # the client went away mid-answer
        rows = aitrace.events(run_id=first["run_id"])
        self.assertIn("cancel", {r["phase"] for r in rows})
        self.assertEqual(next(r for r in rows if r["phase"] == "task_finish")["status"], "cancelled")


class FindCapabilitiesTest(unittest.TestCase):
    def test_never_widens_and_no_local_checks(self):
        from personalbb_worker import capabilities
        seen = {}
        real = capabilities.retrieve

        def spy(query, **kw):
            seen.update(kw)
            return real(query, **kw)

        with mock.patch.object(capabilities, "retrieve", side_effect=spy):
            out = ai.find_capabilities({"query": "minha carteira e performance", "limit": 50}, False)
        self.assertEqual((seen["allow_portfolio"], seen["check_local"], seen["limit"]), (False, False, ai.MAX_CAPS))
        self.assertFalse(out["allow_portfolio"])
        for c in out["selected"] + out["unavailable"]:  # a personal one is never "available" without the opt-in
            if c.get("privacy_class") == ai_exposure.PERSONAL:
                self.assertEqual(c["status"], "missing_permission", c["id"])
        self.assertTrue(out["unavailable"])
        for bad in ({}, {"query": ""}, {"query": 5}, "x"):
            with self.assertRaises(ValueError):
                ai.find_capabilities(bad, False)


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
        prev_consent = store.kv_get(ai.CONSENT_KEY)
        ai_consent()
        ai._db().execute("DELETE FROM ai_usage")
        ai._db().commit()
        store.kv_set("ai:settings", json.dumps({}))
        sent = []

        def fake_open(url, source, headers=None, json_body=None, timeout=600):
            sent.append(json.loads(json.dumps(json_body)))
            return text_turn("ok")

        try:
            with mock.patch.object(ai.secrets, "get", side_effect=lambda n: "test-key" if n == ai.KEY_NAME else None), \
                    mock.patch.object(ai, "_catalogue", return_value="- /api/x"), \
                    mock.patch.object(ai, "open_stream", side_effect=fake_open):
                list(ai.ask({"text": "o que mostram?", "ctx": {"panels": raw, "attach": [
                    {"kind": "screen", "slot": 1}, {"kind": "screen", "slot": 2}, {"kind": "screen", "slot": 7}]}}).events)
        finally:
            store.kv_set(ai.CONSENT_KEY, prev_consent if prev_consent is not None else "null")
        first = sent[0]["messages"][0]["content"][0]["text"]
        self.assertIn("leia-o com read_panel(slot=1)", first)
        self.assertIn("painel 2 da tela — painel pessoal oculto", first)
        self.assertNotIn("painel 7", first)


if __name__ == "__main__":
    unittest.main()
