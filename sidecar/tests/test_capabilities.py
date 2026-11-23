"""CAPS (PBB-02/03/04/18): semantic capability catalogue, availability resolver and intent retriever.

No network: keys, packs and source health are patched; ai.settings() is patched for the permission boundary."""

from _isolation import TMP as _TMP  # noqa: F401

import json
import unittest
from unittest import mock

from personalbb_worker import ai, ai_exposure, apidoc, app, capabilities as caps, net, packs, secrets

PRIORITY_COMMANDS = {"DESC", "FIN", "COMP", "DCF", "WACC", "SCORE", "FFLD", "DCFMC", "DOCS", "NEWS", "NSIG", "EE", "ANR",
                     "CHART", "TRA", "HOME", "W", "ALRT", "SALT", "CAL", "ERN", "GMM", "WEI", "MKT", "MACRO", "CURVE",
                     "FOCUS", "CROSS", "TESE", "DECI", "ARGOS", "LEDGER", "PERF", "RISK", "EXPO", "ATTR", "REGM", "RMAP",
                     "RBT", "BTST", "BENCH", "FACT", "VINT", "SURP", "REG", "SDIAG"}
REQUIRED = ("id", "route_pattern", "route_template", "command", "contract_tag", "contract_version", "coverage_status",
            "problem", "inputs", "markets", "frequency", "units", "return_basis", "temporality", "outputs",
            "dependencies", "privacy_class", "limitations", "examples", "keywords")


def _settings(allow: bool):
    return mock.patch.object(ai, "settings", lambda: {"allow_portfolio": allow})


class _Env:
    """No keys (unless listed), packs absent (unless listed), every source healthy, the given ASK setting."""

    def __init__(self, keys=(), packs_ok=(), stats=None, allow=False):
        self.patches = [
            mock.patch.object(caps, "_has_key", lambda cn, conns: cn in keys),
            mock.patch.object(packs, "available", lambda p: p in packs_ok),
            mock.patch.dict(net.STATS, stats or {}, clear=True),
            mock.patch("personalbb_worker.connectors.disabled", lambda: set()),
            _settings(allow),
        ]

    def __enter__(self):
        for p in self.patches:
            p.start()
        return self

    def __exit__(self, *a):
        for p in reversed(self.patches):
            p.stop()


def _find(res, cid):
    for bucket in ("can_run", "partial", "blocked"):
        for it in res[bucket]:
            if it["id"] == cid:
                return bucket, it
    raise AssertionError(f"{cid} not in result")


class CatalogueTest(unittest.TestCase):
    def test_freshness_is_clean(self):
        self.assertEqual(caps.check_catalogue_freshness(), [])

    def test_every_get_route_is_discoverable_and_none_invented(self):
        cat = caps.catalogue()
        app_patterns = {p for p, _ in app.ROUTES_GET}
        listed = {c["route_pattern"] for c in cat}
        self.assertEqual(app_patterns - listed, set(), "routes missing from the catalogue")
        self.assertEqual(listed - app_patterns, set(), "catalogue lists routes that do not exist")
        ids = [c["id"] for c in cat]
        self.assertEqual(len(ids), len(set(ids)))
        for c in cat:
            for k in REQUIRED:
                self.assertIn(k, c, f"{c['id']} lacks {k}")
            self.assertIn(c["coverage_status"], caps.COVERAGE)
            self.assertEqual(set(c["dependencies"]), {"connectors", "packs", "sources"})
        self.assertGreaterEqual(sum(c["coverage_status"] == "enriched" for c in cat), 50)
        self.assertGreater(sum(c["coverage_status"] == "auto_discovered" for c in cat), 100)

    def test_priority_flows_are_enriched(self):
        enriched = [c for c in caps.catalogue(include_auto=False)]
        self.assertTrue(PRIORITY_COMMANDS <= {c["command"] for c in enriched},
                        PRIORITY_COMMANDS - {c["command"] for c in enriched})
        self.assertEqual({c["flow"] for c in enriched}, set(caps.FLOWS))
        for c in enriched:
            self.assertTrue(c["problem"]["pt"] and c["problem"]["en"], c["id"])
            self.assertTrue(c["limitations"]["pt"] and c["limitations"]["en"], c["id"])
            self.assertTrue(c["examples"] and c["keywords"], c["id"])
            self.assertIn(c["temporality"], caps.TEMPORALITY)
            self.assertIn(c["return_basis"], caps.RETURN_BASIS)

    def test_privacy_is_read_from_ai_exposure(self):
        for c in caps.catalogue():
            self.assertEqual(c["privacy_class"], ai_exposure.route_class(c["route_pattern"]), c["id"])
        p = caps._BY_ID["cap.company.fin"]["route_pattern"]
        with mock.patch.dict(ai_exposure._ROUTE_CLASS, {p: ai_exposure.PERSONAL}):
            self.assertEqual(caps.get("cap.company.fin")["privacy_class"], ai_exposure.PERSONAL)
            self.assertTrue(any("cap.company.fin" in x and "privacy" in x for x in caps.check_catalogue_freshness()))
        self.assertTrue(caps.get("cap.company.ffld")["public_when"])

    def test_contracts_are_looked_up(self):
        self.assertEqual((caps.get("cap.company.fin")["contract_tag"], caps.get("cap.company.fin")["contract_version"]),
                         ("fin.v1", 1))
        self.assertEqual(caps.get("cap.portfolio.perf")["contract_tag"], "perf.v1")
        self.assertIsNone(caps.get("cap.quant.regm")["contract_tag"])

    def test_temporality_tags(self):
        t = {c["id"]: c["temporality"] for c in caps.catalogue(include_auto=False)}
        self.assertEqual(t["cap.quant.regm"], "in_sample_descriptive")
        self.assertEqual(t["cap.quant.rmap"], "in_sample_descriptive")
        for cid in ("cap.quant.rbt", "cap.quant.btst", "cap.quant.bench"):
            self.assertEqual(t[cid], "out_of_sample_test", cid)
        self.assertEqual(t["cap.company.dcf_asof"], "point_in_time")
        self.assertEqual(t["cap.quant.vint"], "point_in_time")
        self.assertEqual(t["cap.quant.vint_asof"], "point_in_time")
        self.assertEqual(t["cap.portfolio.attr"], "approximate_reconstructed")
        self.assertIn({"when": "asof=YYYY-MM-DD", "temporality": "point_in_time"},
                      caps.get("cap.company.dcf")["temporality_modes"])

    def test_catalogue_carries_no_secret_names_or_values(self):
        with mock.patch.object(secrets, "lookup", lambda name: ("SECRETVALUE-123", "credential")):
            text = json.dumps(caps.h_capabilities({}), ensure_ascii=False, default=str)
        self.assertNotIn("SECRETVALUE-123", text)
        self.assertNotIn("BRAPI_TOKEN", text)

    def test_http_routes_are_documented_and_exposure_declared(self):
        for p, fn in caps.ROUTES_GET:
            d = apidoc.describe("GET", p, fn)
            self.assertTrue(d["summary"], p)
            self.assertIn(p, caps.EXPOSURE)
            live = ai_exposure.route_class(p)
            if live is not None:  # once the lead wires the module into app / ai_exposure
                self.assertEqual(live, caps.EXPOSURE[p], p)
        self.assertEqual(caps.EXPOSURE[r"^/api/capabilities/check$"], ai_exposure.NEVER)


class AvailabilityTest(unittest.TestCase):
    def test_available(self):
        with _Env():
            res = caps.resolve_availability(["cap.start.macro"], market="BR")
        bucket, it = _find(res, "cap.start.macro")
        self.assertEqual((bucket, it["status"]), ("can_run", "available"))

    def test_missing_key_names_connector_and_part(self):
        with _Env():
            res = caps.resolve_availability(["cap.company.fin", "cap.company.desc"], market="US")
        bucket, it = _find(res, "cap.company.fin")
        self.assertEqual((bucket, it["status"]), ("blocked", "missing_key"))
        issue = next(i for i in it["issues"] if i["reason"] == "missing_key")
        self.assertEqual(issue["connector"], "edgar")
        self.assertTrue(issue["unlocks"]["pt"] and issue["unlocks"]["en"])
        self.assertEqual(_find(res, "cap.company.desc")[0], "partial")  # profile part only
        with _Env(keys={"edgar"}):
            self.assertEqual(_find(caps.resolve_availability(["cap.company.fin"], market="US"), "cap.company.fin")[0],
                             "can_run")

    def test_missing_permission(self):
        with _Env(allow=False):
            res = caps.resolve_availability(["cap.portfolio.ledger", "cap.company.ffld", "cap.start.monitor"])
        self.assertEqual(_find(res, "cap.portfolio.ledger")[1]["status"], "missing_permission")
        self.assertEqual(_find(res, "cap.portfolio.ledger")[0], "blocked")
        # PUBLIC_WHEN routes keep a public variant: partial, not blocked
        self.assertEqual(_find(res, "cap.company.ffld")[:1] + (_find(res, "cap.company.ffld")[1]["status"],),
                         ("partial", "missing_permission"))
        self.assertEqual(_find(res, "cap.start.monitor")[0], "partial")
        with _Env(allow=True):
            res = caps.resolve_availability(["cap.portfolio.ledger"])
        self.assertNotIn("missing_permission", [i["reason"] for i in _find(res, "cap.portfolio.ledger")[1]["issues"]])

    def test_provider_plan(self):
        with _Env(keys={"brapi", "factset"}):  # without FactSet, the missing optional key outranks the plan note
            res = caps.resolve_availability(["cap.company.comps"], market="BR")
        bucket, it = _find(res, "cap.company.comps")
        self.assertEqual((bucket, it["status"]), ("partial", "provider_plan"))
        self.assertEqual(it["missing_parts_rule"], caps.MISSING_IS_NOT_ZERO)

    def test_source_down(self):
        with _Env(stats={"brapi": {"circuit": "open", "failures_in_row": 5}}):
            res = caps.resolve_availability(["cap.company.prices", "cap.start.gmm"], market="BR")
        self.assertEqual(_find(res, "cap.company.prices")[1]["status"], "source_down")
        self.assertEqual(_find(res, "cap.company.prices")[0], "blocked")
        with _Env(stats={"Tiingo": {"failures_in_row": net.BREAKER_THRESHOLD}}):
            res = caps.resolve_availability(["cap.company.prices"], market="US")
        self.assertEqual(_find(res, "cap.company.prices")[0], "partial")  # Yahoo still answers US prices

    def test_delayed_data(self):
        with _Env():
            res = caps.resolve_availability(["cap.start.mkt"], need_intraday=True)
            calm = caps.resolve_availability(["cap.start.mkt"])
        self.assertEqual(_find(res, "cap.start.mkt")[1]["status"], "delayed_data")
        self.assertEqual(_find(res, "cap.start.mkt")[0], "partial")
        self.assertEqual(_find(calm, "cap.start.mkt")[0], "can_run")  # a note, not a demotion, without intraday
        self.assertIn("delayed_data", [i["reason"] for i in _find(calm, "cap.start.mkt")[1]["issues"]])

    def test_short_history(self):
        with _Env():
            res = caps.resolve_availability(["cap.company.prices"], market="BR", horizon_days=400)
        self.assertEqual(_find(res, "cap.company.prices")[1]["status"], "short_history")
        with _Env(keys={"brapi"}):
            res = caps.resolve_availability(["cap.company.prices"], market="BR", horizon_days=400)
        self.assertEqual(_find(res, "cap.company.prices")[1]["status"], "available")

    def test_missing_pack(self):
        with _Env():
            res = caps.resolve_availability(["cap.quant.reg", "cap.quant.sdiag"])
        self.assertEqual(_find(res, "cap.quant.reg")[:1] + (_find(res, "cap.quant.reg")[1]["status"],),
                         ("blocked", "missing_pack"))
        self.assertEqual(_find(res, "cap.quant.sdiag")[1]["status"], "missing_pack")
        self.assertEqual(_find(res, "cap.quant.sdiag")[0], "partial")  # only the scipy extras
        with _Env(packs_ok={"analysis"}):
            self.assertEqual(_find(caps.resolve_availability(["cap.quant.reg"]), "cap.quant.reg")[0], "can_run")

    def test_unsupported(self):
        with _Env():
            res = caps.resolve_availability(["cap.nope", "cap.company.prices", "cap.company.fin"], need_intraday=True,
                                            market="CRYPTO")
        self.assertEqual(_find(res, "cap.nope")[1]["status"], "unsupported")
        self.assertEqual(_find(res, "cap.company.prices")[1]["status"], "unsupported")
        self.assertEqual(_find(res, "cap.company.fin")[1]["status"], "unsupported")

    def test_all_states_are_distinct_and_known(self):
        self.assertEqual(len(set(caps.STATES)), 9)
        with _Env():
            res = caps.resolve_availability(None, need_intraday=True, horizon_days=5000, market="BR")
        reasons = {i["reason"] for b in ("can_run", "partial", "blocked") for it in res[b] for i in it["issues"]}
        self.assertTrue(reasons <= set(caps.STATES))

    def test_alternatives_disclose_difference(self):
        with _Env():
            res = caps.resolve_availability(["cap.start.mkt"], need_intraday=True)
        alt = next(a for a in res["alternatives"] if a["to"] == "cap.start.fx")
        self.assertIn("PTAX", alt["difference"]["pt"])
        self.assertIn("not an intraday price", alt["difference"]["en"])
        with _Env(stats={"brapi": {"circuit": "open"}}):
            res = caps.resolve_availability(["cap.start.wei"])
        proxy = next(a for a in res["alternatives"] if a["to"] == "cap.company.prices")
        self.assertIn("proxy", proxy["difference"]["en"])
        with _Env(), _settings(False):
            every = caps.resolve_availability(None, need_intraday=True, market="BR")
        self.assertTrue(every["alternatives"])
        for a in every["alternatives"]:
            self.assertTrue(a["difference"]["pt"] and a["difference"]["en"], a)
        self.assertIn("never zero", every["rules"]["missing_is_not_zero"]["en"])


class RetrievalTest(unittest.TestCase):
    Q = "Monte meu acompanhamento de empresas exportadoras: dólar, juros, resultados e riscos às minhas teses"

    def test_portuguese_intent_without_mnemonics(self):
        with _Env(allow=False):
            r = caps.retrieve(self.Q)
        # plain words only ("tese" is ordinary Portuguese as well as the TESE mnemonic)
        self.assertFalse({c.upper() for c in r["concepts"]} & PRIORITY_COMMANDS - {"TESE"})
        sel = {s["id"] for s in r["selected"]}
        self.assertLessEqual(len(sel), 8)
        self.assertTrue(sel & {"cap.start.fx", "cap.start.mkt", "cap.start.macro"}, sel)  # dólar
        self.assertTrue(sel & {"cap.start.curve", "cap.start.wirp", "cap.start.focus", "cap.start.macro"}, sel)  # juros
        self.assertTrue(sel & {"cap.start.ern", "cap.company.ee", "cap.company.em", "cap.company.fin"}, sel)  # resultados
        self.assertFalse(any(s["privacy_class"] == "personal" and s["bucket"] == "blocked" for s in r["selected"]))
        unavailable = {u["id"]: u for u in r["unavailable"]}
        self.assertTrue({"cap.portfolio.tese", "cap.portfolio.argos"} & set(unavailable), list(unavailable))
        for u in unavailable.values():
            self.assertTrue(u["issues"])
        tese = unavailable.get("cap.portfolio.tese") or unavailable["cap.portfolio.argos"]
        self.assertEqual(tese["status"], "missing_permission")
        with _Env(allow=True):
            r2 = caps.retrieve(self.Q)
        self.assertTrue({s["id"] for s in r2["selected"]} & {"cap.portfolio.tese", "cap.portfolio.argos",
                                                             "cap.portfolio.risk"})

    def test_english_intents(self):
        with _Env():
            dcf = caps.retrieve("what is the fair value of the company by discounted cash flow?", limit=3)
            tr = caps.retrieve("total return including dividends", limit=3)
            regime = caps.retrieve("is the market in a bull or bear regime", limit=3)
        self.assertIn("cap.company.dcf", [s["id"] for s in dcf["selected"]])
        self.assertTrue({"cap.company.tr", "cap.company.tra"} & {s["id"] for s in tr["selected"]})
        self.assertIn("cap.quant.regm", [s["id"] for s in regime["selected"]])

    def test_accents_and_determinism(self):
        with _Env():
            a = caps.retrieve("fluxo de caixa descontado e balanço")
            b = caps.retrieve("FLUXO DE CAIXA DESCONTADO E BALANCO")
            c = caps.retrieve("fluxo de caixa descontado e balanço")
        self.assertEqual([s["id"] for s in a["selected"]], [s["id"] for s in b["selected"]])
        self.assertEqual(a, c)
        self.assertIn("cap.company.dcf", [s["id"] for s in a["selected"]][:3])

    def test_expand_and_limit(self):
        with _Env():
            small = caps.retrieve("juros dolar inflacao resultados risco", limit=2)
            big = caps.retrieve("juros dolar inflacao resultados risco", limit=2, expand=True)
        self.assertEqual(len(small["selected"]), 2)
        self.assertTrue(small["can_expand"])
        self.assertGreater(len(big["selected"]), 2)
        self.assertFalse(big["can_expand"])
        self.assertGreaterEqual(small["total_matches"], len(big["selected"]))

    def test_no_match(self):
        with _Env():
            r = caps.retrieve("xyzzy plugh")
        self.assertEqual((r["selected"], r["total_matches"]), ([], 0))


class PermissionBoundaryTest(unittest.TestCase):
    def test_explicit_argument_only_narrows(self):
        with _settings(False):
            self.assertFalse(caps.effective_allow_portfolio(True))
            self.assertFalse(caps.effective_allow_portfolio(None))
        with _settings(True):
            self.assertTrue(caps.effective_allow_portfolio(None))
            self.assertFalse(caps.effective_allow_portfolio(False))
        with mock.patch.object(ai, "settings", side_effect=RuntimeError("boom")):
            self.assertFalse(caps.effective_allow_portfolio(None))  # fails closed

    def test_public_retrieve_route_never_widens_nor_reads_local_state(self):
        with _Env(allow=True), mock.patch.object(caps, "_has_key", side_effect=AssertionError("key state read")), \
                mock.patch.object(packs, "available", side_effect=AssertionError("pack state read")):
            r = caps.h_retrieve({"q": RetrievalTest.Q, "allow_portfolio": "1"})
        self.assertFalse(r["allow_portfolio"])
        self.assertEqual(r["local_checks"], "skipped")
        reasons = {i["reason"] for part in ("selected", "unavailable") for s in r[part] for i in s["issues"]}
        self.assertFalse(reasons & {"missing_key", "provider_plan", "missing_pack", "source_down"})
        self.assertFalse(any(s["privacy_class"] == "personal" and not s["bucket"] == "partial" for s in r["selected"]))

    def test_check_route_reads_the_setting_not_the_request(self):
        with _Env(allow=False):
            r = caps.h_check({"ids": "cap.portfolio.ledger", "allow_portfolio": "1"})
        self.assertFalse(r["allow_portfolio"])
        self.assertEqual(_find(r, "cap.portfolio.ledger")[1]["status"], "missing_permission")
        with _Env(allow=True):
            r = caps.h_check({"ids": "cap.portfolio.ledger"})
        self.assertTrue(r["allow_portfolio"])

    def test_check_route_never_returns_key_values(self):
        with mock.patch.object(secrets, "lookup", lambda name: ("SECRETVALUE-123", "credential")), _settings(False):
            text = json.dumps(caps.h_check({}), ensure_ascii=False, default=str)
        self.assertNotIn("SECRETVALUE-123", text)

    def test_never_routes_excluded_from_public_catalogue_and_retrieve(self):
        cat = caps.h_capabilities({})["items"]
        self.assertFalse(any(c.get("privacy_class") in (ai_exposure.NEVER, None) for c in cat))
        with _Env(allow=True):
            r = caps.retrieve("telemetry secrets account settings")
        for part in ("selected", "unavailable"):
            self.assertFalse(any(c.get("privacy_class") in (ai_exposure.NEVER, None) for c in r[part]))


if __name__ == "__main__":
    unittest.main()
