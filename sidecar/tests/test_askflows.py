"""W5-3: the ready-made ASK workflows (askflows.py), the read_panel routes and the MCP pins of the roadmap functions —
every route a workflow step names exists and is open to ASK without the personal-data opt-in."""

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
        defaults = {"TICKER": "PETR4", "UNIVERSE": "IBOV", "PERIOD": "CY2025"}
        seen = set()
        for wid, b in askflows.BUILTIN.items():
            for lang in ("pt", "en"):
                spec = wf.clean_workflow(b[lang])
                for st in wf.render(spec, {p["name"]: defaults[p["name"]] for p in spec["params"]}):
                    for path in _paths(st["prompt"]):
                        seen.add(path)
                        why = ai.route_allowed(path, {}, False)
                        self.assertIsNone(why, f"{wid}/{lang}: {path} → {why}")
                    if st["tools"]:
                        self.assertIn("suggest_followups", ai.clean_pin(st["tools"]))
        self.assertIn("/api/dcfmc/PETR4", seen)
        self.assertIn("/api/xscr/concepts", seen)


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
