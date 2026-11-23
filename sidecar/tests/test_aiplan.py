"""PBB-05/06/07/08: aiplan.py — intent planning and clarifications, the recoverable executor (cache, limits, retries,
cancellation, retry_failed) and the three reference flows, offline with a stand-in fetch. The ai_exposure check runs
for real before every stand-in call, so the permission tests exercise the actual policy."""

from _isolation import TMP as _TMP  # noqa: F401

import copy
import unittest
from unittest import mock

from personalbb_worker import admission, ai, aiplan, capabilities, thesis

PERSONAL_PREFIXES = ("/api/home", "/api/argos", "/api/ledger", "/api/tese", "/api/deci", "/api/monitor", "/api/watch",
                     "/api/perf", "/api/risk", "/api/expo", "/api/alerts", "/api/salt")


class FakeAPI:
    """fetch(route, allow) stand-in: payloads by path (no query); fail[path] = exception or list of exceptions raised
    in order before succeeding; on_call(n, route) runs before each call."""

    def __init__(self, data=None, fail=None, on_call=None):
        self.data = data or {}
        self.fail = dict(fail or {})
        self.on_call = on_call
        self.calls: list[str] = []

    def __call__(self, route, allow):
        self.calls.append(route)
        if self.on_call:
            self.on_call(len(self.calls), route)
        path = route.split("?")[0]
        f = self.fail.get(path)
        if isinstance(f, list):
            if f:
                raise f.pop(0)
        elif f is not None:
            raise f
        return copy.deepcopy(self.data.get(path, {"items": [], "asof": "2026-11-20", "source": "fake"}))


COMPANY = {
    "/api/security/PETR4": {"security": {"ticker": "PETR4", "name": "Petrobras", "currency": "BRL", "source": "cvm"},
                            "asof": "2026-11-20"},
    "/api/dcf/PETR4": {"valuation": {"per_share": 42.5, "upside": 0.12, "price": 38.0}, "currency": "BRL",
                       "metadata": {"asof": "2026-09-30", "currency": "BRL", "unit": "BRL/share", "stale": False,
                                    "partial": False}, "source": "cvm"},
    "/api/fscore/PETR4": {"years": [{"piotroski": {"score": 7}, "altman": {"z": None}, "beneish": {"m": -2.4}}],
                          "as_of": "2025-12-31", "source": "cvm"},
    "/api/docs/PETR4": {"items": [{"title": "Fato relevante", "date": "2026-11-10", "link": "https://example.invalid/d"}],
                        "source": "cvm", "asof": "2026-11-20"},
}


class Base(unittest.TestCase):
    def setUp(self):
        ai.save_settings({"allow_portfolio": False})
        self.addCleanup(ai.save_settings, {"allow_portfolio": False})

    def opt_in(self):
        ai.save_settings({"allow_portfolio": True})


class PlanTest(Base):
    def test_company_analysis_plan(self):
        p = aiplan.build_plan("Faça uma análise da PETR4")
        self.assertEqual(p["flow"], "company_analysis")
        self.assertEqual(p["assets"], ["PETR4"])
        self.assertEqual(p["clarifications_needed"], [])
        routes = [s["route"] for s in p["steps"]]
        for r in ("/api/security/PETR4", "/api/fin/PETR4", "/api/comps/PETR4", "/api/dcf/PETR4", "/api/wacc/PETR4",
                  "/api/docs/PETR4", "/api/nsig/PETR4"):
            self.assertIn(r, routes)
        for s in p["steps"]:
            self.assertEqual(set(s["title"]), {"pt", "en"})
            self.assertIn(s["status"], ("pending", "blocked"))
            self.assertTrue(s["capability_id"].startswith("cap."))
        self.assertEqual([x["command"] for x in p["expected_panels"]],
                         ["PETR4 DESC", "PETR4 FIN", "PETR4 COMP", "PETR4 DCF", "PETR4 SCORE", "PETR4 DOCS"])
        self.assertTrue(all(x["group"] == "A" for x in p["expected_panels"]))
        self.assertGreater(p["estimated_cost_usd"], 0)
        self.assertEqual(set(p["objective"]), {"pt", "en"})
        for k in ("needed_sources", "availability", "limitations", "horizon", "currency"):
            self.assertIn(k, p)

    def test_intents(self):
        self.assertEqual(aiplan.build_plan("Bom dia, o que mudou no mercado?")["flow"], "start_of_day")
        self.assertEqual(aiplan.build_plan("Revisar a tese 3")["flow"], "thesis_review")
        self.assertEqual(aiplan.build_plan("Como estão juros e inflação no Brasil?")["flow"], "macro_monitor")
        self.assertEqual(aiplan.build_plan("valuation", ctx={"ticker": "VALE3"})["assets"], ["VALE3"])
        self.assertEqual(aiplan.build_plan("compare $AAPL e MSFT.US")["assets"], ["MSFT.US", "AAPL.US"])

    def test_start_of_day_plan_public_without_opt_in(self):
        p = aiplan.build_plan("Revisão do início do dia")
        self.assertFalse(p["allow_portfolio"])
        self.assertFalse(p["personal_mode"])
        for s in p["steps"]:
            self.assertFalse(s["route"].startswith(PERSONAL_PREFIXES), s["route"])
        self.assertTrue(p["limitations"])
        self.opt_in()
        p = aiplan.build_plan("Revisão do início do dia")
        self.assertTrue(p["personal_mode"])
        self.assertIn("/api/home", [s["route"] for s in p["steps"]])

    def test_thesis_plan_blocked_without_opt_in(self):
        p = aiplan.build_plan("revisar tese #3")
        self.assertEqual(p["thesis_id"], 3)
        self.assertTrue(p["steps"])
        self.assertTrue(all(s["status"] == "blocked" for s in p["steps"]))
        self.assertEqual(p["clarifications_needed"], [])  # it cannot run at all: the limitation says why, no question
        self.assertTrue(p["limitations"])
        self.opt_in()
        p = aiplan.build_plan("revisar tese #3")
        self.assertTrue(all(s["status"] == "pending" for s in p["steps"]))
        self.assertEqual([c["field"] for c in aiplan.build_plan("revisar minha tese")["clarifications_needed"]],
                         ["thesis_id"])

    def test_explicit_true_never_widens(self):
        p = aiplan.build_plan("Revisão do início do dia", allow_portfolio=True)
        self.assertFalse(p["allow_portfolio"])
        self.assertFalse(aiplan.RecoverableExecutor(allow_portfolio=True).allow_portfolio)
        self.opt_in()
        self.assertFalse(aiplan.build_plan("início do dia", allow_portfolio=False)["allow_portfolio"])  # narrows


class ClarificationTest(Base):
    def fields(self, prompt, **kw):
        return [c["field"] for c in aiplan.build_plan(prompt, **kw)["clarifications_needed"]]

    def test_missing_ticker(self):
        self.assertEqual(self.fields("Analise a empresa para mim"), ["ticker"])

    def test_horizon_and_currency_only_when_material(self):
        self.assertEqual(self.fields("Compare o desempenho de PETR4 e AAPL.US"), ["horizon", "currency"])
        self.assertEqual(self.fields("Compare o desempenho de PETR4 e AAPL.US em 1 ano, em reais"), [])
        self.assertEqual(self.fields("Compare o desempenho de PETR4 e VALE3"), ["horizon"])  # same currency
        self.assertEqual(self.fields("Compare o desempenho de PETR4 e VALE3 no ano (YTD)"), [])
        self.assertEqual(self.fields("valuation da PETR4"), [])  # point in time: no horizon question
        self.assertEqual(self.fields("Analise a WEGE3"), [])

    def test_ambiguous_goal(self):
        self.assertEqual(self.fields("qwzx plorf"), ["goal"])

    def test_horizon_parsing(self):
        self.assertEqual(aiplan.extract_horizon("nos últimos 6 meses"), {"label": "6M", "days": 180})
        self.assertEqual(aiplan.extract_horizon("em 3 anos"), {"label": "3Y", "days": 1095})
        self.assertEqual(aiplan.extract_horizon("90 dias"), {"label": "90D", "days": 90})
        self.assertIsNone(aiplan.extract_horizon("sem janela"))


class ExecutorTest(Base):
    def test_cache_reuses_completed_steps(self):
        api = FakeAPI()
        ex = aiplan.RecoverableExecutor(fetch=api)
        steps = [aiplan._step("a", "x", None, "/api/news?ticker=PETR4&limit=5", "a", "a"),
                 aiplan._step("b", "x", None, "/api/news?limit=5&ticker=PETR4", "b", "b")]  # same route, other order
        st = ex.run(steps)
        self.assertEqual(len(api.calls), 1)
        self.assertEqual(st["cache_hits"], 1)
        self.assertTrue(st["completed"]["b"]["from_cache"])
        st2 = ex.run([aiplan._step("c", "x", None, "/api/news?ticker=PETR4&limit=5", "c", "c")])
        self.assertEqual(len(api.calls), 1)  # a later run on the same executor reuses it too
        self.assertIn("c", st2["completed"])
        self.assertIn(ex.cache_key("/api/news?limit=5&ticker=PETR4"), ex.step_cache)
        self.assertEqual(ex.cache_key("/api/x?b=2&a=1"), '["/api/x?a=1&b=2", false]')

    def test_transient_retry_and_permanent_failure(self):
        api = FakeAPI(fail={"/api/gmm": [OSError("timeout")], "/api/wei": ValueError("bad"),
                            "/api/calendar": [OSError("a"), OSError("b")]})
        ex = aiplan.RecoverableExecutor(fetch=api, max_retries=1)
        st = ex.run([aiplan._step("g", "m", None, "/api/gmm", "g", "g"), aiplan._step("w", "m", None, "/api/wei", "w", "w"),
                     aiplan._step("c", "m", None, "/api/calendar", "c", "c")])
        self.assertEqual(st["completed"]["g"]["attempts"], 2)              # one transient failure, retried once
        self.assertEqual(st["failed"]["w"]["kind"], "invalid")              # not retried
        self.assertEqual(st["failed"]["w"]["attempts"], 1)
        self.assertEqual(st["failed"]["c"]["kind"], "transient")            # retries exhausted
        self.assertEqual(st["failed"]["c"]["attempts"], 2)
        self.assertEqual(api.calls.count("/api/wei"), 1)

    def test_permission_is_checked_before_any_call(self):
        api = FakeAPI()
        st = aiplan.RecoverableExecutor(fetch=api).run([aiplan._step("h", "p", None, "/api/home", "h", "h"),
                                                        aiplan._step("g", "m", None, "/api/gmm", "g", "g")])
        self.assertEqual(st["failed"]["h"]["kind"], "permission")
        self.assertEqual(api.calls, ["/api/gmm"])

    def test_real_api_get_refuses_personal_route(self):
        st = aiplan.RecoverableExecutor().run([aiplan._step("h", "p", None, "/api/home", "h", "h")])  # ai.api_get
        self.assertEqual(st["failed"]["h"]["kind"], "permission")
        self.assertEqual(st["calls"], 0)

    def test_max_calls_and_budget(self):
        api = FakeAPI()
        steps = [aiplan._step(f"s{i}", "x", None, f"/api/news?limit={i + 1}", "s", "s") for i in range(5)]
        st = aiplan.RecoverableExecutor(fetch=api, max_calls=3).run(steps)
        self.assertEqual(len(st["completed"]), 3)
        self.assertEqual({f["kind"] for f in st["failed"].values()}, {"max_calls"})
        self.assertEqual(st["stopped"], "max_calls")
        api2 = FakeAPI()
        st = aiplan.RecoverableExecutor(fetch=api2, budget_cap_usd=0).run(steps)
        self.assertEqual(api2.calls, [])
        self.assertEqual({f["kind"] for f in st["failed"].values()}, {"budget"})
        st = aiplan.RecoverableExecutor(fetch=FakeAPI(), budget_cap_usd=10).run(steps)
        self.assertEqual(len(st["completed"]), 5)
        self.assertGreater(st["estimated_cost_usd"], 0)

    def test_cancellation_mid_run_keeps_completed_and_retry_resumes(self):
        tok = admission.CancelToken()
        api = FakeAPI(on_call=lambda n, r: tok.cancel("client gone") if n == 2 else None)
        ex = aiplan.RecoverableExecutor(fetch=api)
        steps = [aiplan._step(f"s{i}", "x", None, f"/api/news?limit={i + 1}", "s", "s") for i in range(4)]
        with admission.use_token(tok):
            st = ex.run(steps)
        self.assertTrue(st["cancelled"])
        self.assertEqual(st["stopped"], "cancelled")
        self.assertEqual(sorted(st["completed"]), ["s0", "s1"])  # the call in flight when cancelled still finished
        self.assertEqual({f["kind"] for f in st["failed"].values()}, {"cancelled"})
        self.assertEqual(len(api.calls), 2)
        ex.retry_failed(st)  # a new request (no cancelled token): only the failed steps run
        self.assertEqual(sorted(st["completed"]), ["s0", "s1", "s2", "s3"])
        self.assertEqual(st["failed"], {})
        self.assertFalse(st["cancelled"])
        self.assertEqual(len(api.calls), 4)

    def test_cancelled_exception_from_fetch(self):
        def boom(route, allow):
            raise admission.Cancelled("timeout")
        st = aiplan.RecoverableExecutor(fetch=boom).run([aiplan._step("a", "x", None, "/api/gmm", "a", "a"),
                                                         aiplan._step("b", "x", None, "/api/wei", "b", "b")])
        self.assertTrue(st["cancelled"])
        self.assertEqual({k: v["kind"] for k, v in st["failed"].items()}, {"a": "cancelled", "b": "cancelled"})

    def test_facts_carry_provenance_and_missing_is_not_zero(self):
        api = FakeAPI(COMPANY)
        st = aiplan.RecoverableExecutor(fetch=api).run([aiplan._step("dcf", "valuation", None, "/api/dcf/PETR4", "d", "d"),
                                                        aiplan._step("scores", "scores", None, "/api/fscore/PETR4?years=1",
                                                                     "s", "s")])
        f = {x["label"]: x for x in st["completed"]["dcf"]["facts"]}
        self.assertEqual(f["value_per_share"], {"label": "value_per_share", "value": 42.5, "unit": "BRL/share",
                                                "currency": "BRL", "asof": "2026-09-30", "source": "cvm",
                                                "route": "/api/dcf/PETR4"})
        for x in st["completed"]["dcf"]["facts"] + st["completed"]["scores"]["facts"]:
            self.assertEqual(set(x), {"label", "value", "unit", "currency", "asof", "source", "route"})
        sc = {x["label"]: x["value"] for x in st["completed"]["scores"]["facts"]}
        self.assertEqual(sc, {"piotroski_f": 7.0, "beneish_m": -2.4})  # altman z is None: absent, not 0
        self.assertEqual(st["completed"]["scores"]["missing"], ["altman_z"])


class CompanyFlowTest(Base):
    def test_partial_analysis_and_retry_failed(self):
        api = FakeAPI(COMPANY, fail={"/api/fin/PETR4": ValueError("sem demonstrações"), "/api/comps/PETR4": [OSError("x")]})
        ex = aiplan.RecoverableExecutor(fetch=api)
        out = aiplan.company_analysis_blocks("petr4", executor=ex)
        self.assertEqual(out["ticker"], "PETR4")
        self.assertTrue(out["partial"])
        self.assertEqual(out["failed_blocks"], ["financials"])
        self.assertEqual(out["blocks"]["peers"]["status"], "ok")             # transient failure retried
        self.assertEqual(out["blocks"]["financials"]["status"], "failed")
        self.assertEqual(out["blocks"]["valuation"]["status"], "ok")
        self.assertEqual(set(out["blocks"]), set(aiplan.COMPANY_BLOCKS))
        kinds = {(u["kind"], u.get("step")) for u in out["uncertainties"]}
        self.assertIn(("missing", "financials"), kinds)
        self.assertIn(("missing_field", "scores"), kinds)                     # altman z
        self.assertEqual([p["command"] for p in out["workspace"]["panels"]],
                         ["PETR4 DESC", "PETR4 FIN", "PETR4 COMP", "PETR4 DCF", "PETR4 SCORE", "PETR4 DOCS"])
        self.assertTrue(all(p["group"] == "A" for p in out["workspace"]["panels"]))
        vals = {f["label"]: f for f in out["blocks"]["valuation"]["facts"]}
        self.assertEqual(vals["value_per_share"]["route"], "/api/dcf/PETR4")
        n = len(api.calls)
        del api.fail["/api/fin/PETR4"]
        st = ex.retry_failed(out["plan_state"])
        self.assertEqual(st["failed"], {})
        self.assertIn("financials", st["completed"])
        self.assertEqual(api.calls[n:], ["/api/fin/PETR4"])                   # only the failed block re-ran

    def test_invalid_ticker(self):
        with self.assertRaises(ValueError):
            aiplan.company_analysis_blocks("não é ticker")


ARGOS = {"theses": [{"id": 7, "ticker": "PETR4", "title": "Petro", "level": "alert",
                     "signals": [{"id": "inval_near", "level": "alert", "pt": "perto da invalidação", "en": "near"}]},
                    {"id": 8, "ticker": "VALE3", "title": "Vale", "level": None, "signals": []}],
         "today": "2026-11-20"}
HOME = {"alerts": {"state": "ok", "triggers": [{"ticker": "PETR4", "message": "PETR4 cruzou 14", "at": "2026-11-20T10:00"}],
                   "filings": [{"ticker": "VALE3", "subject": "Fato relevante", "importance": "high", "delivered": "x"},
                               {"ticker": "ITUB4", "subject": "Aviso", "importance": "low", "delivered": "x"}]},
        "calendar": {"state": "ok", "econ": {"items": [{"title": "IPCA", "importance": 3, "at": "09:00", "country": "BR"},
                                                       {"title": "Menor", "importance": 1}]},
                     "earnings": {"items": [{"date": "2026-11-21", "ticker": "VALE3", "kind": "earnings", "held": True}]}}}


class StartOfDayTest(Base):
    def test_public_mode_never_reads_personal_routes(self):
        api = FakeAPI()
        out = aiplan.start_of_day_blocks(tickers=["PETR4"], executor=aiplan.RecoverableExecutor(fetch=api))
        self.assertFalse(out["personal_mode"])
        self.assertIn("ASK", out["note"]["pt"])
        self.assertTrue(api.calls)
        for r in api.calls:
            self.assertFalse(r.startswith(PERSONAL_PREFIXES), r)
        self.assertEqual({r.split("?")[0] for r in api.calls}, {"/api/gmm", "/api/wei", "/api/calendar", "/api/news"})
        self.assertEqual(out["attention"], [])

    def test_explicit_false_and_a_wide_executor_stay_public(self):
        self.opt_in()
        api = FakeAPI()
        wide = aiplan.RecoverableExecutor(fetch=api)
        self.assertTrue(wide.allow_portfolio)
        out = aiplan.start_of_day_blocks(allow_portfolio=False, executor=wide)
        self.assertFalse(out["personal_mode"])
        self.assertFalse(any(r.startswith(PERSONAL_PREFIXES) for r in api.calls))

    def test_personal_mode_with_opt_in(self):
        self.opt_in()
        api = FakeAPI({"/api/home": HOME, "/api/argos": ARGOS})
        out = aiplan.start_of_day_blocks(executor=aiplan.RecoverableExecutor(fetch=api))
        self.assertTrue(out["personal_mode"])
        self.assertIn("/api/home", api.calls)
        self.assertIn("/api/argos?evidence=0", api.calls)
        kinds = [(a["kind"], a.get("ticker")) for a in out["attention"]]
        self.assertIn(("thesis", "PETR4"), kinds)
        self.assertNotIn(("thesis", "VALE3"), kinds)  # quiet thesis
        self.assertIn(("alert", "PETR4"), kinds)
        self.assertIn(("filing", "VALE3"), kinds)
        self.assertNotIn(("filing", "ITUB4"), kinds)  # low importance
        self.assertIn(("earnings", "VALE3"), kinds)
        self.assertEqual([a["title"] for a in out["attention"] if a["kind"] == "economic_event"], ["IPCA"])
        self.assertNotIn("note", out)

    def test_followup_verification_keeps_the_boundary(self):
        self.opt_in()
        v = aiplan.verify_followup_route("/api/home", allow_portfolio=False)
        self.assertFalse(v["allowed"])
        self.assertFalse(v["allow_portfolio"])
        self.assertTrue(aiplan.verify_followup_route("/api/home", allow_portfolio=True)["allowed"])
        api = FakeAPI()
        v = aiplan.verify_followup_route("/api/gmm", allow_portfolio=False, executor=aiplan.RecoverableExecutor(fetch=api))
        self.assertTrue(v["allowed"])
        self.assertEqual(v["result"]["route"], "/api/gmm")
        v = aiplan.verify_followup_route("/api/ledger", allow_portfolio=False, executor=aiplan.RecoverableExecutor(fetch=api))
        self.assertFalse(v["allowed"])
        self.assertEqual(api.calls, ["/api/gmm"])
        ai.save_settings({"allow_portfolio": False})
        self.assertFalse(aiplan.verify_followup_route("/api/home", allow_portfolio=True)["allowed"])  # never widens


TESE = {"id": 7, "ticker": "PETR4", "title": "Petro", "side": "long", "status": "ativa", "target": 20.0,
        "inval_price": 14.0, "inval_text": "Se o governo mudar a política de preços", "horizon": "2027-06-30",
        "catalysts": [{"date": "2026-11-01", "text": "Resultado 3T", "done": False}], "last": 13.5,
        "last_date": "2026-11-19", "price_source": "brapi", "updated_at": "2026-11-01T10:00:00Z"}


class ThesisFlowTest(Base):
    def test_blocked_without_opt_in(self):
        api = FakeAPI()
        out = aiplan.thesis_review_blocks(7, executor=aiplan.RecoverableExecutor(fetch=api))
        self.assertTrue(out["blocked"])
        self.assertTrue(out["requires_portfolio"])
        self.assertEqual(api.calls, [])
        self.assertIsNone(out["calculable_invalidation"])

    def test_three_part_separation(self):
        self.opt_in()
        api = FakeAPI({"/api/tese/7": TESE, "/api/argos": ARGOS,
                       "/api/argos/7": {"thesis_id": 7, "check": {"status": "weakened", "summary": "Leitura da IA",
                                                                  "at": "2026-11-18T09:00:00Z", "model": "m"}},
                       "/api/deci": {"decisions": [], "stats": {}},
                       "/api/docs/PETR4": {"items": [{"title": "Fato relevante", "date": "2026-11-10",
                                                      "link": "https://example.invalid/d"}], "source": "cvm"},
                       "/api/news": {"items": [{"subject": "Petrobras muda preços", "time": "2026-11-19T08:00",
                                                "link": "https://example.invalid/n", "src": "Valor"}]}})
        with mock.patch.object(thesis, "today", return_value="2026-11-20"):
            out = aiplan.thesis_review_blocks(7, executor=aiplan.RecoverableExecutor(fetch=api))
        self.assertFalse(out["blocked"])
        self.assertTrue(out["requires_confirmation"])
        calc = out["calculable_invalidation"]
        self.assertTrue(calc["deterministic"])
        self.assertEqual(calc["verdict"], "invalidation_triggered")
        self.assertEqual(calc["signals"][0]["id"], "inval_near")  # ARGOS deterministic signals of THIS thesis only
        self.assertEqual(len(calc["signals"]), 1)
        self.assertNotIn("Leitura da IA", str(calc))
        kinds = [e["kind"] for e in out["textual_evidence"]]
        self.assertEqual(kinds, ["user_condition", "filing", "news"])
        for e in out["textual_evidence"]:
            self.assertTrue(e["route"])
        self.assertNotIn("Leitura da IA", str(out["textual_evidence"]))
        ai_part = out["ai_interpretation"]
        self.assertEqual(ai_part["label"], thesis.AI_LABEL)
        self.assertEqual(ai_part["content"]["summary"], "Leitura da IA")
        self.assertEqual(ai_part["route"], "/api/argos/7")
        self.assertIn("/api/deci?thesis=7&prices=0", api.calls)
        self.assertIn("/api/news?ticker=PETR4&limit=30", api.calls)
        self.assertFalse(any("/review" in r for r in api.calls))  # the flow never saves nor applies anything
        self.assertEqual(out["save_route"], "/api/tese/7/review")
        self.assertEqual(out["failed_blocks"], [])

    def test_missing_thesis_card_leaves_the_review_partial(self):
        self.opt_in()
        api = FakeAPI(fail={"/api/tese/7": LookupError("tese 7 não existe")})
        out = aiplan.thesis_review_blocks(7, executor=aiplan.RecoverableExecutor(fetch=api))
        self.assertTrue(out["partial"])
        self.assertIsNone(out["calculable_invalidation"])
        self.assertIn("thesis", out["failed_blocks"])
        self.assertFalse(any(r.startswith("/api/docs") for r in api.calls))  # no ticker, no evidence fetch


class SurfaceTest(unittest.TestCase):
    def test_no_http_routes(self):
        self.assertEqual(aiplan.ROUTES_GET, [])
        self.assertEqual(aiplan.ROUTES_POST, [])

    def test_flow_capabilities_exist(self):
        ids = {c["id"] for c in capabilities.catalogue(include_auto=False)}
        steps = aiplan.company_steps("PETR4") + aiplan.start_of_day_steps(True, ["PETR4"]) + \
            aiplan.start_of_day_steps(False) + aiplan.thesis_steps(1) + aiplan.thesis_evidence_steps("PETR4") + \
            aiplan.macro_steps("BR")
        for s in steps:
            self.assertIn(s["capability_id"], ids, s["id"])
            self.assertIsNone(ai.route_allowed(s["route"], {}, True), s["route"])  # every route exists
            if not s["personal"]:
                self.assertIsNone(ai.route_allowed(s["route"], {}, False), s["route"])
            else:
                self.assertIsNotNone(ai.route_allowed(s["route"], {}, False), s["route"])


if __name__ == "__main__":
    unittest.main()
