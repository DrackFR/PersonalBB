"""ASK screen actions (open_panel / open_layout) and the platform catalogue in the system prompt (no network)."""

from _isolation import TMP as _TMP  # noqa: F401
import _isolation  # noqa: E402  (ai_consent)

import json
import time
import unittest
from unittest import mock

from personalbb_worker import ai, store

from test_ai_charts import text_and_tools
from test_ai_cite import text_turn, tool_turn

FUNCS = [
    {"name": "CHART", "title": "Gráfico de preços", "line": "Gráfico de preço + volume numa linha de ferramentas", "sec": True},
    {"name": "GARCH", "title": "Volatilidade GARCH", "line": "GARCH(1,1) com previsão", "sec": True},
    {"name": "WIRP", "title": "Probabilidades do Copom", "line": "Trajetória implícita da Selic"},
    {"name": "CURVE", "title": "Curvas de juros", "line": "Curvas de juros"},
    {"name": "NEWS", "title": "Notícias", "line": "Manchetes"},
    {"name": "ASK", "title": "Assistente de pesquisa (IA)", "line": "Assistente"},
    {"name": "SCREEN.OPEN", "title": "interno", "line": ""},
    {"name": "FUNDO", "title": "x", "usage": "(interno) usado pelo W"},
]
NAMES = {"CHART", "GARCH", "WIRP", "CURVE", "NEWS", "ASK"}


class ActionsTest(unittest.TestCase):
    def setUp(self):
        _isolation.ai_consent()  # AF-5.0: scripted model calls need the user's consent (the gate stays on)
        ai._db().execute("DELETE FROM ai_usage")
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

    # ---- schema
    def test_tool_schemas(self):
        tools = {t["name"]: t for t in ai.TOOLS}
        op = tools["open_panel"]["input_schema"]
        self.assertEqual(op["required"], ["command", "why"])
        self.assertEqual(op["properties"]["where"]["enum"], ["new", "active"])
        self.assertFalse(op["additionalProperties"])
        ol = tools["open_layout"]["input_schema"]
        self.assertEqual(ol["properties"]["commands"]["maxItems"], ai.MAX_LAYOUT)
        self.assertEqual(ai.ACTION_TOOLS, {"suggest_command", "open_panel", "open_layout", "open_workspace",
                                           "edit_workspace"})  # AF-4, PBB-10
        json.dumps(ai.TOOLS)  # serialisable as sent to the API

    # ---- validation
    def test_clean_command(self):
        self.assertEqual(ai.clean_command("  petr4   chart 1y bb ", NAMES), "PETR4 CHART 1Y BB")
        self.assertEqual(ai.clean_command("CURVE BR", NAMES), "CURVE BR")
        self.assertEqual(ai.clean_command("BRENT CMDTY CHART", NAMES), "BRENT CMDTY CHART")
        self.assertEqual(ai.clean_command("PETR4 CHART", None), "PETR4 CHART")  # no catalogue: syntax checks only
        for bad in ("", "x" * 121, ":theme dark", "CLOSE", "LAYOUT 2X2", "12", "PETR4 ASK", "ASK qual a selic",
                    "PETR4 FOO", "PETR4 CHART <script>", "PETR4 CHART; rm"):
            with self.assertRaises(ValueError, msg=bad):
                ai.clean_command(bad, NAMES)
        with self.assertRaises(ValueError):
            ai.clean_command("ASK", None)

    def test_plan_action(self):
        a = ai.plan_action("open_panel", {"command": "petr4 garch", "why": "vol"}, NAMES)
        self.assertEqual(a, {"kind": "open_panel", "commands": ["PETR4 GARCH"], "where": "new", "why": "vol"})
        self.assertEqual(ai.plan_action("open_panel", {"command": "WIRP BR", "where": "active", "why": ""}, NAMES)["where"], "active")
        with self.assertRaises(ValueError):
            ai.plan_action("open_panel", {"command": "WIRP", "where": "elsewhere", "why": ""}, NAMES)
        lay = ai.plan_action("open_layout", {"commands": ["PETR4 CHART", "petr4 chart", "PETR4 GARCH", "NEWS"], "why": "x"}, NAMES)
        self.assertEqual(lay["commands"], ["PETR4 CHART", "PETR4 GARCH", "NEWS"])  # duplicates dropped
        with self.assertRaises(ValueError):
            ai.plan_action("open_layout", {"commands": ["NEWS"] * 5, "why": ""}, NAMES)
        with self.assertRaises(ValueError):
            ai.plan_action("open_layout", {"commands": [], "why": ""}, NAMES)
        with self.assertRaises(ValueError):
            ai.plan_action("open_layout", {"commands": ["NEWS", "CLOSE"], "why": ""}, NAMES)

    # ---- catalogue
    def test_function_catalogue(self):
        cat = ai.function_catalogue(FUNCS)
        self.assertEqual(cat["names"], sorted(NAMES))  # internal ones left out
        self.assertIn("- CHART ‹ativo› — Gráfico de preços: Gráfico de preço + volume numa linha de ferramentas", cat["text"])
        self.assertIn("- WIRP — Probabilidades do Copom: Trajetória implícita da Selic", cat["text"])
        self.assertIn("- CURVE — Curvas de juros\n", cat["text"])  # line equal to the title is not repeated
        self.assertIn("GARCH: '<TICKER> GARCH'", cat["text"])     # tips for registered functions…
        self.assertNotIn("REGM:", cat["text"])                     # …only
        self.assertEqual(ai.function_catalogue(list(reversed(FUNCS)))["text"], cat["text"])  # deterministic
        self.assertEqual(ai.function_catalogue([])["text"], "")

    def test_catalogue_stays_small(self):
        # 150 functions with long help lines: clipped so the block stays under ~3k tokens (≈ 3.6 chars per token).
        many = [{"name": f"F{i:03d}", "title": "Título de função razoavelmente longo " * 2, "line": "Explicação " * 30, "sec": True}
                for i in range(150)]
        many += [{"name": n, "title": n, "line": ""} for n in ("CHART", "GARCH", "VOLS", "REGM", "COT")]
        t0 = time.perf_counter()
        cat = ai.function_catalogue(many)
        self.assertLess(time.perf_counter() - t0, 0.5)
        self.assertLess(len(cat["text"]) / 3.6, 3000)
        for tip in ("CHART options", "VOLS:", "REGM:", "COT:"):
            self.assertIn(tip, cat["text"])

    # ---- the ASK loop
    def test_open_panel_emits_action_and_is_not_a_source(self):
        turns = [tool_turn([("a1", "open_panel", {"command": "petr4 chart 1y", "why": "ver o preço"}),
                            ("a2", "run_sql", {"sql": "SELECT 1 AS one"}),
                            ("a3", "open_panel", {"command": "PETR4 FOO", "why": "inexistente"}),
                            ("a4", "open_layout", {"commands": ["PETR4 CHART", "PETR4 GARCH"], "why": "painel de vol"})]),
                 text_turn("Abri o gráfico [T1].")]
        events, sent = self._run(turns, {"text": "abre o gráfico da PETR4", "functions": FUNCS})
        acts = [e for e in events if e["type"] == "action"]
        self.assertEqual([(a["kind"], a["commands"]) for a in acts],
                         [("open_panel", ["PETR4 CHART 1Y"]), ("open_layout", ["PETR4 CHART", "PETR4 GARCH"])])
        self.assertTrue(all(a["auto"] for a in acts))
        self.assertEqual(acts[0]["where"], "new")
        self.assertEqual([e.get("n") for e in events if e["type"] == "tool"], [None, 1, None, None])
        res = {r["tool_use_id"]: r for r in sent[1]["messages"][-1]["content"]}
        self.assertIn("opens PETR4 CHART 1Y now", res["a1"]["content"])
        self.assertTrue(res["a3"]["is_error"])
        self.assertIn("nenhuma função conhecida", res["a3"]["content"])
        self.assertTrue(res["a2"]["content"].startswith("[T1] "))
        # System prompt: the platform catalogue and the action rules.
        sys_text = sent[0]["system"][0]["text"]
        self.assertIn("Terminal functions (for open_panel", sys_text)
        self.assertIn("- GARCH ‹ativo› — Volatilidade GARCH", sys_text)
        self.assertIn("o que a plataforma tem de bom", sys_text)
        self.assertEqual({t["name"] for t in sent[0]["tools"]} >= {"open_panel", "open_layout"}, True)
        # Transcript keeps the actions (not re-run on reload; the UI shows them as buttons).
        cid = events[-1]["id"]
        turn = ai.conversation({}, cid)["transcript"][-1]
        self.assertEqual([a["commands"] for a in turn["actions"]], [["PETR4 CHART 1Y"], ["PETR4 CHART", "PETR4 GARCH"]])

        # Follow-up without `functions`: the stored catalogue is reused, so the system prompt is byte-identical
        # (prompt cache) and validation still knows the names.
        events2, sent2 = self._run([tool_turn([("b1", "open_panel", {"command": "VALE3 FOO", "why": "x"})]), text_turn("ok")],
                                   {"text": "e a VALE3?", "conv_id": cid})
        self.assertEqual(sent2[0]["system"], sent[0]["system"])
        self.assertFalse([e for e in events2 if e["type"] == "action"])
        self.assertTrue(sent2[1]["messages"][-1]["content"][0]["is_error"])

    def test_action_cap_per_answer(self):
        turns = [tool_turn([("a1", "open_panel", {"command": "PETR4 CHART", "why": "x"}),
                            ("a2", "open_panel", {"command": "PETR4 GARCH", "why": "x"})]),
                 tool_turn([("a3", "open_panel", {"command": "WIRP", "why": "x"}),
                            ("a4", "open_layout", {"commands": ["NEWS", "CURVE"], "why": "x"})]),
                 tool_turn([("a5", "open_panel", {"command": "NEWS", "why": "x"})]),
                 text_turn("ok")]
        events, sent = self._run(turns, {"text": "abre tudo", "functions": FUNCS})
        acts = [e for e in events if e["type"] == "action"]
        self.assertEqual([a["id"] for a in acts], ["a1", "a2", "a3"])
        res = {r["tool_use_id"]: r for r in sent[2]["messages"][-1]["content"]}
        self.assertTrue(res["a4"]["is_error"])
        self.assertIn("limite de 3", res["a4"]["content"])
        self.assertTrue(sent[3]["messages"][-1]["content"][0]["is_error"])

    def test_auto_actions_off(self):
        ai.save_settings({"auto_actions": False})
        self.assertFalse(ai.settings()["auto_actions"])
        turns = [tool_turn([("a1", "open_panel", {"command": "WIRP BR", "why": "Copom"})]), text_turn("Veja o WIRP.")]
        events, sent = self._run(turns, {"text": "mostra o copom", "functions": FUNCS})
        act = next(e for e in events if e["type"] == "action")
        self.assertFalse(act["auto"])
        self.assertIn("auto-run is off", sent[1]["messages"][-1]["content"][0]["content"])
        ai.save_settings({"auto_actions": True})
        self.assertTrue(ai.status()["settings"]["auto_actions"])

    def test_default_on(self):
        self.assertTrue(ai.DEFAULTS["auto_actions"])
        self.assertTrue(ai.settings()["auto_actions"])



BLOCKS = {"flow": "thesis_review", "thesis_id": 7, "blocked": False, "partial": False,
          "calculable_invalidation": {"thesis_id": 7, "verdict": "attention", "triggered": ["horizon"], "checks": [],
                                      "deterministic": True},
          "textual_evidence": [{"kind": "news", "title": "Fato relevante", "route": "/api/news"}],
          "ai_interpretation": {"label": {"pt": "IA", "en": "AI"}, "source": "ARGOS", "content": {"status": "ok"}},
          "sources": [{"route": "/api/tese/7", "asof": "2026-11-20", "source": "TESE"}]}


class ThesisReviewTest(unittest.TestCase):
    """PBB-07: propose_thesis_review stores a pending draft; it never applies it and needs the portfolio opt-in."""

    def setUp(self):
        _isolation.ai_consent()
        ai._db().execute("DELETE FROM ai_usage")
        ai._db().commit()
        store.kv_set("ai:settings", json.dumps({"allow_portfolio": True}))
        from personalbb_worker import aiplan, thesis
        self.saved = []

        def save_review(tid, **kw):
            self.saved.append((tid, kw))
            return {"ok": True, "review": {"id": "abcdef0123456789", "thesis_id": tid, "status": "pending",
                                           "calculable_invalidation": kw["calculable_invalidation"],
                                           "textual_evidence": kw["textual_evidence"],
                                           "ai_interpretation": kw["ai_interpretation"],
                                           "proposed_change": kw["proposed_change"]}}

        self.patches = [
            mock.patch.object(ai.secrets, "get", side_effect=lambda n: "test-key" if n == ai.KEY_NAME else None),
            mock.patch.object(ai, "_catalogue", return_value="- /api/x"),
            mock.patch.object(thesis, "exists", side_effect=lambda tid: int(tid) == 7),
            mock.patch.object(thesis, "save_review", side_effect=save_review),
            mock.patch.object(thesis, "apply_review", side_effect=AssertionError("never applied by ASK")),
            mock.patch.object(aiplan, "thesis_review_blocks", return_value=BLOCKS)]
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
            return turns.pop(0)

        with mock.patch.object(ai, "open_stream", side_effect=fake_open):
            events = list(ai.ask(body).events)
        return events, sent

    def test_draft_stored_and_shown_never_applied(self):
        inp = {"thesis_id": 7, "proposed_status": "Invalidada", "proposed_inval_text": "Perde o suporte de R$ 30",
               "rationale": "O fato relevante contradiz a tese [T1]."}
        events, sent = self._run([text_and_tools("Preparei a revisão.", [("r1", "propose_thesis_review", inp)])],
                                 {"text": "revise a tese 7"})
        self.assertEqual(len(sent), 1)  # text + an accepted draft: no second model call
        act = next(e for e in events if e["type"] == "action")
        self.assertEqual((act["kind"], act["auto"], act["requires_confirmation"], act["thesis_id"], act["review_id"],
                          act["proposed_status"]),
                         ("thesis_review", False, True, 7, "abcdef0123456789", "invalidada"))
        self.assertEqual(act["apply_route"], "/api/tese/7/review/abcdef0123456789/apply")
        self.assertEqual(act["calculable_invalidation"], BLOCKS["calculable_invalidation"])
        self.assertEqual(act["textual_evidence"], BLOCKS["textual_evidence"])
        tid, kw = self.saved[0]
        self.assertEqual(tid, 7)
        self.assertEqual(kw["proposed_change"], {"status": "invalidada", "inval_text": "Perde o suporte de R$ 30"})
        self.assertEqual(kw["ai_interpretation"]["rationale"], "O fato relevante contradiz a tese [T1].")
        self.assertEqual(kw["ai_interpretation"]["argos"], BLOCKS["ai_interpretation"])
        self.assertEqual(kw["calculable_invalidation"], BLOCKS["calculable_invalidation"])  # never the model's
        tool_ev = next(e for e in events if e["type"] == "tool" and e["name"] == "propose_thesis_review")
        self.assertNotIn("n", tool_ev)
        turn = ai.conversation({}, events[0]["id"])["transcript"][-1]
        self.assertEqual(turn["actions"][0]["kind"], "thesis_review")

    def test_needs_the_opt_in(self):
        store.kv_set("ai:settings", json.dumps({"allow_portfolio": False}))
        events, sent = self._run([text_and_tools("Vou revisar.", [("r1", "propose_thesis_review", {"thesis_id": 7})])],
                                 {"text": "revise a tese 7"})
        self.assertEqual(len(sent), 1)  # final refusal: nothing for the model to fix
        self.assertFalse([e for e in events if e["type"] == "action"])
        res = next(e for e in events if e["type"] == "tool_result" and e["id"] == "r1")
        self.assertIn("PortfolioOptInRequired", res["error"])
        self.assertEqual(self.saved, [])
        with self.assertRaises(ai.PortfolioOptInRequired):
            ai.propose_thesis_review({"thesis_id": 7}, "yes")  # only the literal True

    def test_bad_inputs_go_back(self):
        for inp, word in (({"thesis_id": 99}, "não existe"), ({"thesis_id": "x"}, "thesis_id"),
                          ({"thesis_id": 7, "proposed_status": "vendida"}, "proposed_status"),
                          ({"thesis_id": 7, "proposed_inval_text": "x" * 600}, "longo demais"),
                          ({"thesis_id": 7, "apply": True}, "campos desconhecidos")):
            events, sent = self._run([text_and_tools("Ok.", [("r1", "propose_thesis_review", inp)]), text_turn("Ok.")],
                                     {"text": "revise"})
            self.assertEqual(len(sent), 2, word)
            res = sent[1]["messages"][-1]["content"][0]
            self.assertTrue(res["is_error"])
            self.assertIn(word, res["content"])
        self.assertEqual(self.saved, [])

    def test_one_per_answer(self):
        turns = [text_and_tools("Ok.", [("r1", "propose_thesis_review", {"thesis_id": 7}),
                                        ("r2", "propose_thesis_review", {"thesis_id": 7})])]
        events, sent = self._run(turns, {"text": "revise"})
        self.assertEqual([e["id"] for e in events if e["type"] == "action"], ["r1"])
        self.assertEqual(len(self.saved), 1)


class CaveatsTest(unittest.TestCase):
    def test_attr_and_perf(self):
        attr = {"rows": [], "benchmark_reconstruction": {"approximate": True, "approximation_gap": -0.0123}}
        self.assertIn("APROXIMADO", ai.method_caveats("/api/attr?period=1Y", attr)[0])
        self.assertIn("-0.0123", ai.method_caveats("/api/attr", attr)[0])
        self.assertEqual(ai.method_caveats("/api/attr", {"benchmark_reconstruction": {"approximate": False}}), [])
        wrapped = {"contract": "x.v1", "metadata": {}, "data": {"excluded": ["AAPL.US", "MSFT.US"], "fx_errors": {"USD": "x"}}}
        notes = ai.method_caveats("/api/perf", wrapped)
        self.assertIn("2 posição", notes[0])
        self.assertNotIn("AAPL", " ".join(notes))
        self.assertIn("1 moeda", notes[1])
        self.assertIn("somente BRL", ai.method_caveats("/api/perf/stats", {"currency_mode": "brl_only", "excluded": []})[0])
        self.assertEqual(ai.method_caveats("/api/fin/PETR4", attr), [])
        self.assertIn("RESSALVA DE MÉTODO", ai.SYSTEM)
        for name in ("find_capabilities", "edit_workspace", "propose_thesis_review"):
            self.assertIn(name, ai.SYSTEM)
            self.assertIn(name, ai.TOOL_NAMES)
            self.assertIn(name, ai.NO_CITE)
        json.dumps(ai.TOOLS)


if __name__ == "__main__":
    unittest.main()
