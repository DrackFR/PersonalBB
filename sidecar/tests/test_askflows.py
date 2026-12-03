"""W5-3: the ready-made ASK workflows (askflows.py), the read_panel routes and the MCP pins of the roadmap functions —
every route a workflow step names exists and is open to ASK without the personal-data opt-in, except in the workflows
marked requires_portfolio (PBB-07 thesis review), whose routes are open only with it."""

from _isolation import TMP as _TMP  # noqa: F401

import re
import unittest

from personalbb_worker import ai, ai_exposure, aiworkflows as wf, app, askflows, mcp

_PATH = re.compile(r"/api/[A-Za-z0-9_./\-^<>]+(?:\?[^\s)]*)?")


def _paths(prompt: str) -> list[str]:
    out = []
    for p in _PATH.findall(prompt):
        p = p.rstrip(".,;:")
        if "<" not in p:
            out.append(p)
    return out


class BuiltinTest(unittest.TestCase):
    def test_every_builtin_validates_in_both_languages(self):
        for wid, b in askflows.BUILTIN.items():
            self.assertTrue(wid.startswith(askflows.PREFIX))
            self.assertEqual(set(b), {"pt", "en"})
            pt, en = (wf.clean_workflow(b[k]) for k in ("pt", "en"))
            self.assertEqual([p["name"] for p in pt["params"]], [p["name"] for p in en["params"]], wid)
            self.assertEqual(len(pt["steps"]), len(en["steps"]), wid)
            self.assertEqual([s["tools"] for s in pt["steps"]], [s["tools"] for s in en["steps"]], wid)
            self.assertNotEqual(pt["title"], en["title"], wid)

    def test_listing_carries_both_languages_and_no_storage(self):
        d = wf.listing()
        self.assertEqual(len(d["builtin"]["pt"]), len(askflows.BUILTIN))
        self.assertEqual([x["id"] for x in d["builtin"]["pt"]], [x["id"] for x in d["builtin"]["en"]])
        self.assertTrue(all(x["builtin"] for x in d["builtin"]["en"]))
        self.assertFalse(any(str(x["id"]).startswith(askflows.PREFIX) for x in d["items"]))  # never stored

    def test_render_builtin_by_id_and_language(self):
        out = wf.run({"id": "builtin-company", "values": {"TICKER": "vale3"}, "lang": "en"})
        self.assertEqual(out["title"], "Analyse a company")
        self.assertIn("/api/fscore/VALE3", out["steps"][1]["prompt"])
        self.assertNotIn("$TICKER", " ".join(s["prompt"] for s in out["steps"]))
        self.assertEqual(wf.run({"id": "builtin-company"})["title"], "Analisar empresa")  # default value, pt
        with self.assertRaises(LookupError):
            wf.run({"id": "builtin-nope"})
        with self.assertRaises(ValueError):
            wf.run({"id": "builtin-company", "values": {"TICKER": "não é ticker!"}})
        self.assertEqual(wf.run({"id": "builtin-company", "lang": "en-US"})["title"], "Analyse a company")

    def test_saving_a_builtin_id_creates_a_user_copy(self):
        b = askflows.spec("builtin-company", "pt")
        out = wf.save({**b, "id": "builtin-company", "title": "Minha cópia"})
        try:
            self.assertRegex(out["item"]["id"], r"^[0-9a-f]{16}$")
            self.assertEqual(len(out["builtin"]["pt"]), len(askflows.BUILTIN))  # the ready-made list is unchanged
        finally:
            wf.delete({"id": out["item"]["id"]})

    def test_tips_name_registered_routes(self):
        """Every /api/… path a how-to tip names resolves to a registered GET route."""
        for fn, tip in ai.PLATFORM_TIPS:
            for path in re.findall(r"/api/[A-Za-z0-9/_<>\-]+", tip):
                if path.endswith("/"):  # "/api/surprise/…": a family of routes, not one
                    continue
                p = path.replace("/<T>", "/PETR4").replace("/<code>", "/GC")
                self.assertIsNotNone(ai_exposure.resolve(p, app.ROUTES_GET), f"{fn}: {path}")

    def test_every_named_route_exists_and_is_public(self):
        defaults = {"TICKER": "PETR4", "UNIVERSE": "IBOV", "PERIOD": "CY2025", "THESIS": "1",
                    "MONTHS": "3", "STAGE": "WIP", "DAYS": "30"}  # MONTHS/STAGE/DAYS: RMS workflows (rmsask)
        seen = set()
        for wid, b in askflows.BUILTIN.items():
            personal = askflows.requires_portfolio(wid)
            refused = 0
            for lang in ("pt", "en"):
                spec = wf.clean_workflow(b[lang])
                for st in wf.render(spec, {p["name"]: defaults[p["name"]] for p in spec["params"]}):
                    for path in _paths(st["prompt"]):
                        seen.add(path)
                        # every named route exists and is open WITH the opt-in; a public workflow's also without it
                        why = ai.route_allowed(path, {}, True)
                        self.assertIsNone(why, f"{wid}/{lang}: {path} → {why}")
                        if personal:
                            refused += ai.route_allowed(path, {}, False) is not None
                        else:
                            why = ai.route_allowed(path, {}, False)
                            self.assertIsNone(why, f"{wid}/{lang}: {path} → {why}")
                    if st["tools"]:
                        self.assertIn("suggest_followups", ai.clean_pin(st["tools"]))
            if personal:  # the marker is honest: without the opt-in the workflow cannot read what it needs
                self.assertGreater(refused, 0, wid)
        self.assertIn("/api/dcfmc/PETR4", seen)
        self.assertIn("/api/xscr/concepts", seen)
        self.assertIn("/api/tese/1", seen)


class ReferenceFlowsTest(unittest.TestCase):
    """PBB-05/06/07: the three reference flows mirrored by aiplan.py."""

    def tearDown(self):
        ai.save_settings({"allow_portfolio": False})

    def _routes(self, wid, values=None, lang="pt"):
        spec = wf.clean_workflow(askflows.BUILTIN[wid][lang])
        steps = wf.render(spec, values or {})
        return steps, [p for st in steps for p in _paths(st["prompt"])]

    def test_company_flow_covers_every_block_and_builds_the_workspace(self):
        for lang in ("pt", "en"):
            steps, routes = self._routes("builtin-company", {"TICKER": "VALE3"}, lang)
            for r in ("/api/security/VALE3", "/api/fin/VALE3", "/api/comps/VALE3", "/api/dcf/VALE3", "/api/wacc/VALE3",
                      "/api/fscore/VALE3?years=1", "/api/docs/VALE3", "/api/nsig/VALE3"):
                self.assertIn(r, routes, lang)
            last = steps[-1]
            self.assertIn("open_workspace", last["tools"])
            for fn in ("DESC", "FIN", "COMP", "DCF", "SCORE", "DOCS"):
                self.assertIn(f"'VALE3 {fn}'", last["prompt"])
                self.assertEqual(ai.clean_command(f"VALE3 {fn}"), f"VALE3 {fn}")
            for st in steps[:-1]:  # every data step asks for the route/date (or period) of its numbers
                self.assertRegex(st["prompt"], r"(rota|route|data|date|exercício|fiscal year|período|period|asof|as-of)")

    def test_start_of_day_names_public_routes_only(self):
        steps, routes = self._routes("builtin-start-of-day")
        self.assertEqual({r.split("?")[0] for r in routes}, {"/api/gmm", "/api/wei", "/api/calendar", "/api/news"})
        for r in routes:
            self.assertIsNone(ai.route_allowed(r, {}, False), r)
        text = " ".join(st["prompt"] for st in steps)
        for personal in ("/api/home", "/api/argos", "/api/ledger", "/api/tese", "/api/deci", "/api/monitor"):
            self.assertNotIn(personal, text)
        self.assertIn("ASK → Ajustes", text)  # the personal part is conditional on the opt-in, and says so
        self.assertFalse(askflows.requires_portfolio("builtin-start-of-day"))
        self.assertIsNone(askflows.blocked_reason("builtin-start-of-day"))

    def test_thesis_review_requires_the_opt_in_and_never_applies(self):
        self.assertTrue(askflows.requires_portfolio("builtin-thesis-review"))
        for lang in ("pt", "en"):
            steps, routes = self._routes("builtin-thesis-review", {"THESIS": "7"}, lang)
            self.assertIn("/api/tese/7", routes)
            self.assertIn("/api/argos/7", routes)
            for r in routes:
                self.assertIsNone(ai.route_allowed(r, {}, True), r)
            self.assertIsNotNone(ai.route_allowed("/api/tese/7", {}, False))
            text = " ".join(st["prompt"] for st in steps)
            self.assertNotIn("/apply", text)  # proposing only: applying is the user's confirmation in TESE
            for st in steps:
                self.assertNotIn("open_workspace", st["tools"])
        ai.save_settings({"allow_portfolio": False})
        self.assertIn("ASK", askflows.blocked_reason("builtin-thesis-review"))
        ai.save_settings({"allow_portfolio": True})
        self.assertIsNone(askflows.blocked_reason("builtin-thesis-review"))
        self.assertIsNotNone(askflows.blocked_reason("builtin-thesis-review", allow_portfolio=False))  # narrows only

    def test_listing_marks_permission_and_flow(self):
        rows = {x["id"]: x for x in askflows.listing("en")}
        self.assertTrue(rows["builtin-thesis-review"]["requires_portfolio"])
        self.assertFalse(rows["builtin-start-of-day"]["requires_portfolio"])
        self.assertFalse(rows["builtin-company"]["requires_portfolio"])
        self.assertEqual(rows["builtin-company"]["flow"], "company_analysis")
        self.assertEqual(rows["builtin-start-of-day"]["flow"], "start_of_day")
        self.assertEqual(rows["builtin-thesis-review"]["flow"], "thesis_review")
        self.assertIsNone(rows["builtin-tech-screen"]["flow"])
        self.assertEqual(set(askflows.REQUIRES_PORTFOLIO) - set(askflows.BUILTIN), set())


class PanelRoutesTest(unittest.TestCase):
    def test_new_functions(self):
        self.assertEqual(ai.panel_routes("SCORE", "WEGE3", []), ["/api/fscore/WEGE3"])
        self.assertEqual(ai.panel_routes("OPTA", "PETR4", ["2026-12"]), ["/api/opta/PETR4"])
        self.assertEqual(ai.panel_routes("ERNM", "AAPL.US", []), ["/api/ernm/AAPL.US"])
        self.assertEqual(ai.panel_routes("NSIG", "VALE3", []), ["/api/nsig/VALE3"])
        self.assertEqual(ai.panel_routes("NSIG", None, ["@CARTEIRA"]), [])  # the ranking may be the user's list
        self.assertEqual(ai.panel_routes("AUCT", None, []), ["/api/auct/us"])
        self.assertEqual(ai.panel_routes("AUCT", None, ["BR"]), ["/api/auct/br"])
        self.assertEqual(ai.panel_routes("AUCT", None, ["MAT"]), ["/api/auct/us/maturities"])
        for fn in ("CFTC", "SURP", "VXC"):
            self.assertEqual(len(ai.panel_routes(fn, None, [])), 1)
        for fn, sec in (("SCORE", "WEGE3"), ("OPTA", "PETR4"), ("ERNM", "PETR4"), ("NSIG", "VALE3"), ("AUCT", None),
                        ("CFTC", None), ("SURP", None), ("VXC", None)):
            for r in ai.panel_routes(fn, sec, []):
                self.assertIsNone(ai.route_allowed(r, {}, False), r)


class McpTest(unittest.TestCase):
    def test_roadmap_pins_resolve_and_are_public(self):
        cat = mcp.catalogue()
        tools = {p["tool"] for p in cat["pinned"]}
        for tool in ("fundamental_scores", "dcf_monte_carlo", "cftc_positioning", "technical_screen",
                     "options_analytics", "option_strategy", "earnings_implied_move", "us_options_chain",
                     "vix_futures_curve", "news_signals", "macro_surprise", "treasury_auctions", "series_diagnostics",
                     "chart_studies"):
            self.assertIn(tool, tools)

    def test_roadmap_modules_have_a_category(self):
        cat = mcp.catalogue()
        mods = {"cotscreen", "fscores", "techscreen", "techind", "optagg", "football", "newssignals", "surprise",
                "auctions", "optionsus", "optstrat", "earnmove", "memorystats", "dcfmc", "xbrlscreen"}
        found = {r["module"]: r["category"] for r in cat["routes"] if r["module"] in mods}
        self.assertEqual(set(found), mods)
        self.assertNotIn("other", found.values())

    def test_roadmap_routes_have_a_summary(self):
        for r in mcp.catalogue()["routes"]:
            if r["path"].startswith(("/api/cftc", "/api/fscore", "/api/ffld", "/api/nsig", "/api/surprise", "/api/dcfmc",
                                     "/api/xscr", "/api/tscr")):
                self.assertTrue(r["summary"], r["path"])


if __name__ == "__main__":
    unittest.main()
