"""Workspace operations (PBB-09 / PBB-10, wsops.py): normalisation of legacy workspaces, every patch operation, command
safety, all-or-nothing application, the optimistic-concurrency guard and the exact inverse patch (pure functions: no
database, no network, no model)."""

from _isolation import TMP as _TMP  # noqa: F401  (must come before personalbb_worker)

import copy
import json
import unittest

from personalbb_worker import app, wsops


def ws(**kw):
    base = {"ws_id": "w1", "name": "Teste", "version": 3, "layout": "auto", "goal": None, "params": {},
            "panels": [{"uid": "a", "command": "PETR4 CHART 3M", "group": "A"},
                       {"uid": "b", "command": "PETR4 DESC", "group": "A"},
                       {"uid": "c", "command": "PORT"}]}
    return {**base, **kw}


def patch(*ops, base=3, **kw):
    return {"base_version": base, "ops": list(ops), **kw}


def uids(w):
    return [p["uid"] for p in w["panels"]]


def strip_version(w):
    return {k: v for k, v in w.items() if k != "version"}


class NormalizeTest(unittest.TestCase):
    def test_v2_shape_and_nothing_lost(self):
        raw = {"id": "legacy-1", "name": "Meu espaço", "layout": "2x2", "tree": {"x": 1}, "windows": [], "custom": [1, 2],
               "panels": [{"id": 7, "group": "b", "pinned": True, "ctx": {"fn": "CHART", "security": "PETR4", "tails": ["3M"]}, "back": []},
                          {"uid": "keep", "command": "  vale3   desc "},
                          {"uid": "keep", "command": "PORT", "rect": {"x": 1}},   # repeated uid
                          "RISK"]}
        before = copy.deepcopy(raw)
        out = wsops.normalize_workspace(raw)
        self.assertEqual(raw, before)  # the input is never touched
        self.assertEqual((out["schema_version"], out["ws_id"], out["version"], out["goal"], out["params"], out["layout"]),
                         (2, "legacy-1", 1, None, {}, "2x2"))
        self.assertEqual([p["uid"] for p in out["panels"]], ["p1", "keep", "p2", "p3"])  # deterministic fallbacks
        self.assertEqual([p["command"] for p in out["panels"]], ["PETR4 CHART 3M", "vale3 desc", "PORT", "RISK"])
        p0 = out["panels"][0]
        self.assertEqual((p0["group"], p0["pinned"], p0["id"], p0["ctx"]["fn"]), ("B", True, 7, "CHART"))  # fields kept
        self.assertEqual(out["panels"][2]["rect"], {"x": 1})
        self.assertEqual((out["tree"], out["windows"], out["custom"]), ({"x": 1}, [], [1, 2]))
        self.assertEqual(wsops.normalize_workspace(raw), out)  # deterministic
        self.assertEqual(wsops.normalize_workspace(out), out)  # idempotent

    def test_defaults_and_odd_values(self):
        out = wsops.normalize_workspace({})
        self.assertEqual((out["name"], out["version"], out["panels"], out["layout"]), ("Workspace", 1, [], "auto"))
        self.assertRegex(out["ws_id"], r"^ws-[0-9a-f]{10}$")
        for v, want in ((0, 1), (-4, 1), (True, 1), ("5", 1), (7, 7)):
            self.assertEqual(wsops.normalize_workspace({"version": v})["version"], want, v)
        odd = wsops.normalize_workspace({"layout": "mosaic", "goal": "x" * 300, "params": {"ok": 5, "bad key": "x", "obj": {}},
                                         "panels": [{"command": "AIP 0123456789abcdef VALE3", "group": "Z"}, {"draft": True}]})
        self.assertEqual((odd["layout"], odd["layout_legacy"]), ("auto", "mosaic"))
        self.assertEqual(len(odd["goal"]), wsops.MAX_GOAL)
        self.assertEqual(odd["params"], {"ok": "5"})
        self.assertEqual((odd["panels"][0]["aip_id"], odd["panels"][0]["group"]), ("0123456789abcdef", None))
        self.assertTrue(odd["panels"][1]["draft"])
        with self.assertRaises(ValueError):
            wsops.normalize_workspace([])


class CleanPatchTest(unittest.TestCase):
    def test_structure(self):
        add = {"op": "add_panel", "command": "vale3 chart"}
        bad = [
            ({"ops": [add]}, "base_version"),
            ({"base_version": -1, "ops": [add]}, "base_version"),
            ({"base_version": True, "ops": [add]}, "base_version"),
            ({"base_version": 1}, "ops deve ser uma lista de 1 a 12"),
            ({"base_version": 1, "ops": []}, "ops deve ser uma lista de 1 a 12"),
            ({"base_version": 1, "ops": [add] * 13}, "ops deve ser uma lista de 1 a 12"),
            ({"base_version": 1, "ops": [add], "why": "x" * 161}, "why deve ser texto"),
            ({"base_version": 1, "ops": [add], "html": "<b>"}, "campos desconhecidos"),
            ({"base_version": 1, "ops": ["add_panel"]}, "deve ser um objeto"),
            ({"base_version": 1, "ops": [{"op": "drop_table"}]}, "op deve ser um de"),
            ({"base_version": 1, "ops": [{**add, "extra": 1}]}, "campos desconhecidos"),
            ({"base_version": 1, "ops": [{"op": "add_panel"}]}, "exatamente um de command ou draft"),
            ({"base_version": 1, "ops": [{"op": "add_panel", "command": "PORT", "draft": True}]}, "exatamente um"),
            ({"base_version": 1, "ops": [{**add, "group": "G"}]}, "group deve ser A a F"),
            ({"base_version": 1, "ops": [{**add, "at": -1}]}, "at deve ser"),
            ({"base_version": 1, "ops": [{"op": "remove_panel"}]}, "uid é obrigatório"),
            ({"base_version": 1, "ops": [{"op": "remove_panel", "uid": "a b"}]}, "uid inválido"),
            ({"base_version": 1, "ops": [{"op": "reorder_panels", "order": ["a", "a"]}]}, "order deve ser"),
            ({"base_version": 1, "ops": [{"op": "update_params", "uid": "a"}]}, "informe command, security ou tails"),
            ({"base_version": 1, "ops": [{"op": "update_params", "uid": "a", "tails": ["has space"]}]}, "tails deve ser"),
            ({"base_version": 1, "ops": [{"op": "update_params", "uid": "a", "security": "x; drop"}]}, "ticker"),
            ({"base_version": 1, "ops": [{"op": "set_group", "uid": "a"}]}, "group é obrigatório"),
            ({"base_version": 1, "ops": [{"op": "set_layout", "layout": "mosaic"}]}, "layout deve ser um de"),
            ({"base_version": 1, "ops": [{"op": "set_goal"}]}, "informe goal"),
            ({"base_version": 1, "ops": [{"op": "set_goal", "goal": "x" * 121}]}, "goal deve ser texto"),
            ({"base_version": 1, "ops": [{"op": "set_goal", "params": {"k": {"nested": 1}}}]}, "params deve ser"),
            ({"base_version": 1, "ops": [{"op": "set_goal", "params": {f"k{i}": "v" for i in range(13)}}]}, "params deve ser"),
        ]
        for p, word in bad:
            with self.assertRaises(ValueError, msg=p) as cm:
                wsops.clean_patch(p)
            self.assertIn(word, str(cm.exception), p)
            self.assertIn(" / ", str(cm.exception))  # "pt / en"
        with self.assertRaises(ValueError):
            wsops.clean_patch("not json")
        # every problem at once
        with self.assertRaises(ValueError) as cm:
            wsops.clean_patch({"base_version": -1, "ops": [{"op": "add_panel", "command": "PETR4 ASK"}, {"op": "set_layout", "layout": "x"}]})
        for word in ("base_version", "op 1 (add_panel)", "op 2 (set_layout)"):
            self.assertIn(word, str(cm.exception))

    def test_good_patch_is_normalised(self):
        out = wsops.clean_patch(patch(
            {"op": "add_panel", "command": " vale3   chart  1y ", "group": "b", "at": 1},
            {"op": "add_panel", "draft": True},
            {"op": "set_goal", "goal": "  revisar  ", "params": {"ticker": "VALE3", "n": 3}},
            {"op": "update_params", "uid": "a", "security": "vale3", "tails": ["1y"]},
            {"op": "set_group", "uid": "a", "group": None},
            why="  porque  "))
        self.assertEqual(out["why"], "porque")
        self.assertEqual(out["ops"][0], {"op": "add_panel", "command": "VALE3 CHART 1Y", "group": "B", "at": 1})
        self.assertEqual(out["ops"][1], {"op": "add_panel", "draft": True})
        self.assertEqual(out["ops"][2], {"op": "set_goal", "goal": "revisar", "params": {"ticker": "VALE3", "n": "3"}})
        self.assertEqual(out["ops"][3], {"op": "update_params", "uid": "a", "security": "VALE3", "tails": ["1Y"]})
        self.assertEqual(out["ops"][4], {"op": "set_group", "uid": "a", "group": None})
        self.assertEqual(wsops.clean_patch(json.dumps(patch({"op": "set_layout", "layout": "2x2"})))["ops"][0]["layout"], "2x2")

    def test_command_safety(self):
        for cmd, word in (("PETR4 ASK", "ASK"), ("IA", "ASK"), ("RTN RUN x", "RTN"), ("ROTINAS", "RTN"),
                          ("LAYOUT 2X2", "LAYOUT"), ("CLOSE", "CLOSE"), ("GROUP A", "GROUP"),
                          ("PETR4; import os", "não é um comando"), ("__import__('os')", "não é um comando"),
                          ("<script>alert(1)</script>", "não é um comando"), (":q", "não é um comando"),
                          ("x" * 130, "longo demais"), ("12", "não é um comando")):
            for op in ({"op": "add_panel", "command": cmd}, {"op": "replace_panel", "uid": "a", "command": cmd},
                       {"op": "update_params", "uid": "a", "command": cmd}):
                with self.assertRaises(ValueError, msg=(op, cmd)) as cm:
                    wsops.clean_patch(patch(op))
                self.assertIn(word, str(cm.exception), (op, cmd))
        with self.assertRaises(ValueError) as cm:
            wsops.clean_patch(patch({"op": "add_panel", "command": "RTN RUN x"}))
        self.assertIn("RTN", str(cm.exception).split(" / ", 1)[1])  # the English half names it too
        with self.assertRaises(ValueError):
            wsops.clean_patch(patch({"op": "add_panel", "command": {"fn": "PORT"}}))
        # with the function catalogue a command must name a known function
        with self.assertRaises(ValueError):
            wsops.clean_patch(patch({"op": "add_panel", "command": "PETR4 FOO"}), {"CHART"})
        self.assertEqual(wsops.clean_patch(patch({"op": "add_panel", "command": "PETR4 CHART"}), {"CHART"})["ops"][0]["command"], "PETR4 CHART")

    def test_a_model_cannot_use_restore_powers(self):
        snap = {"uid": "a", "command": "ASK", "group": None, "aip_id": None, "params": {}}
        for p in (patch({"op": "add_panel", "uid": "z", "snapshot": {**snap, "uid": "z"}}),
                  patch({"op": "replace_panel", "uid": "a", "snapshot": snap}),
                  {**patch({"op": "replace_panel", "uid": "a", "snapshot": snap}), "sig": "0" * 64}):
            with self.assertRaises(ValueError) as cm:
                wsops.apply_patch(ws(), p)
            self.assertIn("snapshot", str(cm.exception))


class OperationsTest(unittest.TestCase):
    def apply(self, *ops, base=3, w=None, **kw):
        w = w or ws()
        before = copy.deepcopy(w)
        out = wsops.apply_patch(w, patch(*ops, base=base), **kw)
        self.assertEqual(w, before)  # never mutates the input
        return out

    def test_add_panel(self):
        out = self.apply({"op": "add_panel", "command": "vale3 tra 1y", "group": "B", "at": 1})
        self.assertTrue(out["ok"] and not out["conflict"])
        w = out["workspace"]
        self.assertEqual((w["version"], uids(w)[0], uids(w)[2:]), (4, "a", ["b", "c"]))
        new = w["panels"][1]
        self.assertEqual((new["command"], new["group"], new["aip_id"], new["params"]), ("VALE3 TRA 1Y", "B", None, {}))
        self.assertRegex(new["uid"], r"^p\d+$")
        self.assertNotIn(new["uid"], ("a", "b", "c"))
        pv = out["preview"]
        self.assertEqual(len(pv), 1)
        self.assertEqual(sorted(pv[0]), ["after", "before", "op", "summary_en", "summary_pt"])
        self.assertEqual((pv[0]["op"], pv[0]["before"], pv[0]["after"]["command"]), ("add_panel", None, "VALE3 TRA 1Y"))
        self.assertIn("Adicionar", pv[0]["summary_pt"])
        self.assertIn("Add panel", pv[0]["summary_en"])
        # append by default, draft panel, AIP panel
        w2 = self.apply({"op": "add_panel", "draft": True}, {"op": "add_panel", "command": "AIP 0123456789abcdef VALE3"})["workspace"]
        self.assertEqual((w2["panels"][3]["draft"], w2["panels"][3]["command"]), (True, ""))
        self.assertEqual(w2["panels"][4]["aip_id"], "0123456789abcdef")
        self.assertEqual(len(set(uids(w2))), 5)

    def test_panel_limit(self):
        full = ws(panels=[{"uid": f"u{i}", "command": "PORT"} for i in range(8)])
        with self.assertRaises(ValueError) as cm:
            self.apply({"op": "add_panel", "command": "RISK"}, w=full)
        self.assertIn("no máximo 8 painéis", str(cm.exception))
        self.assertIn("at most 8 panels", str(cm.exception))
        # removing first makes room within the same patch
        out = self.apply({"op": "remove_panel", "uid": "u0"}, {"op": "add_panel", "command": "RISK"}, w=full)
        self.assertEqual(len(out["workspace"]["panels"]), 8)
        with self.assertRaises(ValueError):
            self.apply({"op": "add_panel", "command": "RISK", "uid": "u1"}, {"op": "remove_panel", "uid": "u0"}, w=full)

    def test_remove_panel(self):
        out = self.apply({"op": "remove_panel", "uid": "b"})
        self.assertEqual(uids(out["workspace"]), ["a", "c"])
        self.assertEqual((out["preview"][0]["before"]["command"], out["preview"][0]["after"]), ("PETR4 DESC", None))
        with self.assertRaises(ValueError) as cm:
            self.apply({"op": "remove_panel", "uid": "zzz"})
        self.assertIn("painel 'zzz' não existe", str(cm.exception))
        self.assertIn("panel 'zzz' does not exist", str(cm.exception))

    def test_replace_panel(self):
        out = self.apply({"op": "replace_panel", "uid": "a", "command": "vale3 desc"})
        p = out["workspace"]["panels"][0]
        self.assertEqual((p["uid"], p["command"], p["group"]), ("a", "VALE3 DESC", "A"))  # group kept when not given
        out = self.apply({"op": "replace_panel", "uid": "a", "command": "RISK", "group": "C"})
        self.assertEqual(out["workspace"]["panels"][0]["group"], "C")
        out = self.apply({"op": "replace_panel", "uid": "a", "draft": True, "group": None})
        p = out["workspace"]["panels"][0]
        self.assertEqual((p["command"], p["draft"], p["group"]), ("", True, None))
        out = self.apply({"op": "replace_panel", "uid": "a", "command": "AIP 0123456789abcdef"})
        self.assertEqual(out["workspace"]["panels"][0]["aip_id"], "0123456789abcdef")
        with self.assertRaises(ValueError):
            self.apply({"op": "replace_panel", "uid": "nope", "command": "PORT"})

    def test_reorder_panels(self):
        out = self.apply({"op": "reorder_panels", "order": ["c", "a", "b"]})
        self.assertEqual(uids(out["workspace"]), ["c", "a", "b"])
        self.assertEqual((out["preview"][0]["before"], out["preview"][0]["after"]), (["a", "b", "c"], ["c", "a", "b"]))
        for order in (["a", "b"], ["a", "b", "c", "d"], ["a", "b", "x"]):
            with self.assertRaises(ValueError, msg=order) as cm:
                self.apply({"op": "reorder_panels", "order": order})
            self.assertIn("exatamente os uids atuais", str(cm.exception))

    def test_update_params(self):
        # a new command (CHART → TRA, 3M → 1Y)
        p = self.apply({"op": "update_params", "uid": "a", "command": "PETR4 TRA 1Y"})["workspace"]["panels"][0]
        self.assertEqual((p["command"], p["group"]), ("PETR4 TRA 1Y", "A"))
        # only the tails / only the security
        self.assertEqual(self.apply({"op": "update_params", "uid": "a", "tails": ["1y"]})["workspace"]["panels"][0]["command"],
                         "PETR4 CHART 1Y")
        self.assertEqual(self.apply({"op": "update_params", "uid": "a", "security": "vale3"})["workspace"]["panels"][0]["command"],
                         "VALE3 CHART 3M")
        self.assertEqual(self.apply({"op": "update_params", "uid": "a", "tails": []})["workspace"]["panels"][0]["command"],
                         "PETR4 CHART")
        self.assertEqual(self.apply({"op": "update_params", "uid": "a", "security": None})["workspace"]["panels"][0]["command"],
                         "CHART 3M")
        self.assertEqual(self.apply({"op": "update_params", "uid": "c", "security": "ITUB4"})["workspace"]["panels"][0 + 2]["command"],
                         "ITUB4 PORT")  # no security yet: put one in front
        self.assertEqual(self.apply({"op": "update_params", "uid": "a", "command": "VALE3 CHART", "tails": ["5Y"]})["workspace"]["panels"][0]["command"],
                         "VALE3 CHART 5Y")
        # with the function catalogue the split does not rely on how a ticker looks (USDBRL has no digit)
        fx = ws(panels=[{"uid": "f", "command": "USDBRL CHART 3M"}])
        out = self.apply({"op": "update_params", "uid": "f", "tails": ["1Y"]}, w=fx, names={"CHART"})
        self.assertEqual(out["workspace"]["panels"][0]["command"], "USDBRL CHART 1Y")
        # a draft panel needs a command to be adjusted; the result is validated again
        with self.assertRaises(ValueError) as cm:
            self.apply({"op": "update_params", "uid": "d", "security": "VALE3"}, w=ws(panels=[{"uid": "d", "draft": True}]))
        self.assertIn("rascunho", str(cm.exception))
        with self.assertRaises(ValueError):
            self.apply({"op": "update_params", "uid": "a", "tails": ["1Y"]}, names={"CHARTX"})  # no known function any more
        out = self.apply({"op": "update_params", "uid": "d", "command": "PORT"}, w=ws(panels=[{"uid": "d", "draft": True}]))
        self.assertNotIn("draft", out["workspace"]["panels"][0])
        # a legacy panel's ctx follows the command
        leg = ws(panels=[{"id": 1, "ctx": {"fn": "CHART", "security": "PETR4", "tails": ["3M"]}}])
        p = self.apply({"op": "update_params", "uid": "p1", "tails": ["1Y"]}, w=leg)["workspace"]["panels"][0]
        self.assertEqual((p["command"], p["ctx"]["tails"], p["ctx"]["fn"]), ("PETR4 CHART 1Y", ["1Y"], "CHART"))

    def test_set_group_layout_goal(self):
        out = self.apply({"op": "set_group", "uid": "c", "group": "f"}, {"op": "set_group", "uid": "a", "group": None},
                         {"op": "set_layout", "layout": "2x2"},
                         {"op": "set_goal", "goal": "Revisar PETR4", "params": {"ticker": "PETR4"}})
        w = out["workspace"]
        self.assertEqual([p["group"] for p in w["panels"]], [None, "A", "F"])
        self.assertEqual((w["layout"], w["goal"], w["params"], w["version"]), ("2x2", "Revisar PETR4", {"ticker": "PETR4"}, 4))
        self.assertEqual([e["op"] for e in out["preview"]], ["set_group", "set_group", "set_layout", "set_goal"])
        self.assertEqual((out["preview"][0]["before"], out["preview"][0]["after"]), (None, "F"))
        self.assertEqual(out["preview"][3]["after"], {"goal": "Revisar PETR4", "params": {"ticker": "PETR4"}})
        for layout in wsops.LAYOUTS:
            self.assertEqual(self.apply({"op": "set_layout", "layout": layout})["workspace"]["layout"], layout)
        # goal alone leaves params; null clears the goal
        w2 = self.apply({"op": "set_goal", "goal": "x"}, w=ws(params={"k": "v"}))["workspace"]
        self.assertEqual((w2["goal"], w2["params"]), ("x", {"k": "v"}))
        self.assertIsNone(self.apply({"op": "set_goal", "goal": None}, w=ws(goal="old"))["workspace"]["goal"])
        with self.assertRaises(ValueError):
            self.apply({"op": "set_group", "uid": "zzz", "group": "A"})

    def test_legacy_workspace_is_normalised_on_apply(self):
        out = wsops.apply_patch({"name": "velho", "panels": [{"ctx": {"fn": "PORT"}}, {"ctx": {"fn": "RISK"}}]},
                                patch({"op": "reorder_panels", "order": ["p2", "p1"]}, base=1))
        self.assertEqual((out["workspace"]["version"], uids(out["workspace"]), out["workspace"]["schema_version"]), (2, ["p2", "p1"], 2))


class AtomicTest(unittest.TestCase):
    def test_all_or_nothing_and_every_problem_named(self):
        w = ws()
        before = copy.deepcopy(w)
        bad = patch({"op": "add_panel", "command": "VALE3 CHART"}, {"op": "remove_panel", "uid": "ghost"},
                    {"op": "set_layout", "layout": "2x2"}, {"op": "reorder_panels", "order": ["a"]})
        with self.assertRaises(ValueError) as cm:
            wsops.apply_patch(w, bad)
        msg = str(cm.exception)
        self.assertIn("op 2 (remove_panel)", msg)
        self.assertIn("op 4 (reorder_panels)", msg)
        self.assertNotIn("op 1 (", msg)  # the good ops are not blamed
        self.assertEqual(w, before)  # nothing applied: not the add, not the layout, not the version
        # an invalid command in the last op: the first ops leave no trace either
        with self.assertRaises(ValueError):
            wsops.apply_patch(w, patch({"op": "set_layout", "layout": "1"}, {"op": "add_panel", "command": "RTN RUN x"}))
        self.assertEqual(w, before)
        # an op sees the effects of the earlier ones in the same patch
        out = wsops.apply_patch(w, patch({"op": "add_panel", "command": "RISK", "uid": "new"},
                                         {"op": "set_group", "uid": "new", "group": "C"},
                                         {"op": "reorder_panels", "order": ["new", "a", "b", "c"]}))
        self.assertEqual((uids(out["workspace"]), out["workspace"]["panels"][0]["group"]), (["new", "a", "b", "c"], "C"))

    def test_concurrency_conflict(self):
        w = ws(version=5)
        before = copy.deepcopy(w)
        for base in (3, 4, 6, 0):
            out = wsops.apply_patch(w, patch({"op": "set_layout", "layout": "2x2"}, base=base))
            self.assertEqual(out, {
                "ok": False, "conflict": True, "expected_version": base, "current_version": 5,
                "message": "workspace alterado enquanto a resposta era gerada — revise a diferença / "
                           "workspace changed while the answer was generated — revise the diff",
                "suggested_action": "revise_diff"})
        self.assertEqual(w, before)
        ok = wsops.apply_patch(w, patch({"op": "set_layout", "layout": "2x2"}, base=5))
        self.assertTrue(ok["ok"])
        self.assertEqual(ok["workspace"]["version"], 6)
        # a conflicting patch that is also invalid is still invalid (nothing to compare)
        with self.assertRaises(ValueError):
            wsops.apply_patch(w, patch({"op": "set_layout", "layout": "x"}, base=1))
        # a workspace without a version counts as 1
        self.assertEqual(wsops.apply_patch({"panels": []}, patch({"op": "set_layout", "layout": "1"}, base=1))["workspace"]["version"], 2)
        self.assertTrue(wsops.apply_patch({"panels": []}, patch({"op": "set_layout", "layout": "1"}, base=0))["conflict"])


class UndoTest(unittest.TestCase):
    BIG = patch(
        {"op": "add_panel", "command": "VALE3 CHART 1Y", "group": "B", "at": 0},
        {"op": "remove_panel", "uid": "b"},
        {"op": "replace_panel", "uid": "c", "command": "RISK", "group": "D"},
        {"op": "update_params", "uid": "a", "command": "PETR4 TRA 1Y"},
        {"op": "update_params", "uid": "a", "tails": ["5Y"]},
        {"op": "set_group", "uid": "a", "group": None},
        {"op": "set_layout", "layout": "3x1"},
        {"op": "set_goal", "goal": "novo", "params": {"k": "v"}},
        {"op": "reorder_panels", "order": ["a", "c", "p4"]})

    def start(self):
        return ws(goal="velho", params={"antigo": "1"}, layout="cols", custom={"keep": True},
                  panels=[{"uid": "a", "command": "PETR4 CHART 3M", "group": "A", "pinned": True, "rect": {"x": 1, "y": 2}},
                          {"uid": "b", "command": "ASK", "group": "A", "params": {"q": "x"}},   # the user's own ASK panel
                          {"uid": "c", "command": "RTN RUN rotina", "aip_id": None}])

    def test_inverse_restores_the_exact_state(self):
        start = self.start()
        original = copy.deepcopy(start)
        # make the big patch valid against this workspace (uid of the added panel is p4: 3 panels + 1)
        out = wsops.apply_patch(start, {**self.BIG, "ops": [o if o["op"] != "reorder_panels" else
                                                            {"op": "reorder_panels", "order": ["a", "c", "p4"]} for o in self.BIG["ops"]]})
        w1 = out["workspace"]
        self.assertEqual(w1["version"], 4)
        self.assertEqual(uids(w1), ["a", "c", "p4"])
        inv = out["inverse_patch"]
        self.assertEqual((inv["base_version"], len(inv["ops"])), (4, len(self.BIG["ops"])))
        self.assertEqual([o["op"] for o in inv["ops"]][-1], "remove_panel")  # the first op's undo comes last
        back = wsops.apply_patch(w1, inv)
        self.assertTrue(back["ok"], back)
        self.assertEqual(strip_version(back["workspace"]), strip_version(wsops.normalize_workspace(original)))
        self.assertEqual(back["workspace"]["version"], 5)  # the undo is one more version, history only moves forward
        # the user's ASK / RTN panels (and unknown fields: pinned, rect) came back although a model could never add them
        self.assertEqual(back["workspace"]["panels"][1]["command"], "ASK")
        self.assertEqual(back["workspace"]["panels"][0]["rect"], {"x": 1, "y": 2})
        # the inverse of the inverse redoes it
        redo = wsops.apply_patch(back["workspace"], back["inverse_patch"])
        self.assertEqual(strip_version(redo["workspace"]), strip_version(w1))

    def test_each_op_round_trips(self):
        for op in ({"op": "add_panel", "command": "VALE3 DESC", "group": "C", "at": 1},
                   {"op": "add_panel", "draft": True},
                   {"op": "remove_panel", "uid": "b"},
                   {"op": "replace_panel", "uid": "a", "command": "ASKX"},
                   {"op": "replace_panel", "uid": "a", "draft": True},
                   {"op": "reorder_panels", "order": ["c", "b", "a"]},
                   {"op": "update_params", "uid": "a", "tails": ["1Y"]},
                   {"op": "set_group", "uid": "a", "group": "E"},
                   {"op": "set_layout", "layout": "1p2"},
                   {"op": "set_goal", "goal": "g"},
                   {"op": "set_goal", "params": {"a": "b"}},
                   {"op": "set_goal", "goal": None, "params": {}}):
            w0 = wsops.normalize_workspace(ws(goal="old", params={"x": "y"}))
            try:
                out = wsops.apply_patch(w0, patch(op))
            except ValueError:  # ASKX is not refused (a plain word), the rest must apply
                self.fail(op)
            back = wsops.apply_patch(out["workspace"], out["inverse_patch"])
            self.assertEqual(strip_version(back["workspace"]), strip_version(w0), op)

    def test_inverse_is_signed_and_tamper_proof(self):
        w0 = ws()
        out = wsops.apply_patch(w0, patch({"op": "remove_panel", "uid": "a"}))
        inv = out["inverse_patch"]
        self.assertEqual(wsops.clean_patch(inv)["ops"][0]["snapshot"]["command"], "PETR4 CHART 3M")
        # survives the JSON round trip through the UI
        via_json = json.loads(json.dumps(inv))
        self.assertTrue(wsops.apply_patch(out["workspace"], via_json)["ok"])
        # editing anything breaks the signature, and then a snapshot is refused
        forged = copy.deepcopy(inv)
        forged["ops"][0]["snapshot"]["command"] = "ASK"
        with self.assertRaises(ValueError) as cm:
            wsops.apply_patch(out["workspace"], forged)
        self.assertIn("snapshot", str(cm.exception))
        forged2 = copy.deepcopy(inv)
        forged2["base_version"] = 99
        self.assertFalse(wsops._verified(forged2))
        # the inverse is checked against the workspace like any patch: a later edit makes it a conflict
        later = wsops.apply_patch(out["workspace"], patch({"op": "set_layout", "layout": "1"}, base=out["workspace"]["version"]))
        stale = wsops.apply_patch(later["workspace"], inv)
        self.assertTrue(stale["conflict"])
        self.assertEqual((stale["expected_version"], stale["current_version"]), (4, 5))


class RoutesTest(unittest.TestCase):
    def test_registered(self):
        self.assertEqual(wsops.ROUTES_GET, [])
        self.assertEqual([p for p, _ in wsops.ROUTES_POST], [r"^/api/ai/workspace/preview$", r"^/api/ai/workspace/apply$"])
        for _, fn in wsops.ROUTES_POST:
            self.assertIn(" / ", fn.__doc__)  # bilingual docstring
        import re
        for path, fn in (("/api/ai/workspace/preview", wsops.preview), ("/api/ai/workspace/apply", wsops.apply)):
            self.assertTrue(any(re.match(p, path) and f is fn for p, f in wsops.ROUTES_POST), path)

    def test_preview_and_apply(self):
        w = ws()
        body = {"workspace": w, "patch": patch({"op": "set_layout", "layout": "2x2"}, {"op": "add_panel", "command": "VALE3 DESC"})}
        before = copy.deepcopy(body)
        pv = wsops.preview(body)
        self.assertEqual((pv["ok"], pv["conflict"], pv["dry_run"], len(pv["preview"])), (True, False, True, 2))
        self.assertEqual(pv["workspace"]["layout"], "2x2")
        self.assertEqual(body, before)  # nothing changed in what the caller holds
        ap = wsops.apply(body)
        self.assertEqual((ap["ok"], ap["workspace"]["version"]), (True, 4))
        self.assertNotIn("dry_run", ap)
        self.assertEqual(sorted(ap), ["conflict", "inverse_patch", "ok", "preview", "workspace"])
        # conflict answers from both routes
        body["patch"]["base_version"] = 1
        for fn in (wsops.preview, wsops.apply):
            r = fn(body)
            self.assertEqual((r["ok"], r["conflict"], r["expected_version"], r["current_version"], r["suggested_action"]),
                             (False, True, 1, 3, "revise_diff"))
        # catalogue names from the body; malformed bodies are 400s (ValueError)
        body["patch"] = patch({"op": "add_panel", "command": "VALE3 FOO"})
        self.assertTrue(wsops.apply(body)["ok"])
        with self.assertRaises(ValueError):
            wsops.apply({**body, "names": ["CHART"]})
        for bad in (None, {}, {"workspace": w}, {"patch": {}}):
            with self.assertRaises(ValueError, msg=bad):
                wsops.apply(bad)

    def test_wired_into_the_app_once_the_lead_adds_it(self):
        # app.py collects ROUTE_MODULES; until the lead integrator lists wsops there, only the module itself is checked
        if "wsops" in app.ROUTE_MODULES:
            self.assertIn(r"^/api/ai/workspace/apply$", [p for p, _ in app.ROUTES_POST])


if __name__ == "__main__":
    unittest.main()
