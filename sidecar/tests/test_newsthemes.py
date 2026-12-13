import _isolation  # noqa: F401 — must come first (throwaway state/data dirs, test profile)

import json
import re
import unittest
from unittest import mock

from personalbb_worker import ai, ai_exposure, config, newsthemes as nt, store


def _stories():
    """The fixtures set, used as the window of every test (no network, no feed tables)."""
    with mock.patch.object(config, "MODE", "fixtures"):
        return nt.fixture_stories()


def _reply(answer: dict, stop="end_turn", cost=0.0021):
    return {"content": [{"type": "text", "text": json.dumps(answer)}], "model": "claude-haiku-5-5", "_cost": cost, "stop_reason": stop}


def _route(routes, path):
    for pat, fn in routes:
        m = re.match(pat, path)
        if m:
            return pat, fn, m.groups()
    return None


class Base(unittest.TestCase):
    def setUp(self):
        conn = store.db()
        conn.execute("DELETE FROM kv WHERE k LIKE 'ai:newsthemes:%' OR k LIKE 'newsthemes:%'")
        conn.commit()
        self.items = _stories()
        self.feed = mock.patch.object(nt, "stories", side_effect=lambda hours: list(self.items))
        self.feed.start()
        self.addCleanup(self.feed.stop)
        nt.dict_scores.cache_clear()


class Taxonomy(unittest.TestCase):
    def test_every_cobertura_code_maps_to_a_channel(self):
        want = ["N BON", "N CMD", "N ECO", "N EM", "N FUND", "N FX", "N LBO", "N MEZZ", "N MNA", "N NEWPE", "N PE", "N STK", "N VC",
                "NSE CNS", "NSE USS", "NSE OPN"] + [f"NI {c}" for c in (
                    "AIR AIRLEAS ALTCHARTBK ANACHANGE AUP AUT BFWFX BICRED BLPCHRTUPD BLPTECSEM BLPTECSTRT BMRREL BRIEF BULK CARCOL "
                    "CHONITE CNO CON CREDIT DEBTKEY DIRLEND ECO EMD ESG ESGBOND ESGBONDWRP ESGDAILY ESGFIN FIASST FINGREEN FIRPT FISUB "
                    "FXFLOW FXKEY GASMARKET GOODBIZ HMOC HOM LBO LEVLOAN LOADFACT LUX MAR MNA NRGMARKET OILMARKET PE PRIVABF PRIVCRED "
                    "PRIVMKTS PVT PWRMARKET REALDEALS REIT REL RUSONITE SRT SSSALES SWAPSCOL TA TEU UK").split()]
        answered = {a for c in nt.CHANNELS for a in c["answers"]}
        self.assertEqual(sorted(set(want) - answered), [])
        for a in want:
            self.assertIn(nt.resolve(a.split(" ", 1)[1]), nt.BY_CODE, a)

    def test_codes_are_unique_uppercase_and_fit_the_route(self):
        self.assertEqual(len(nt.CODES), len(set(nt.CODES)))
        tails = [a.split(" ", 1)[1] for c in nt.CHANNELS for a in c["answers"]]
        for code in nt.CODES + tails:
            self.assertTrue(re.match(r"^[A-Z][A-Z0-9]{0,11}$", code), code)
        self.assertNotIn("CUSTOM", nt.ALIASES)
        for c in nt.CHANNELS:
            self.assertTrue(c["pt"] and c["en"] and c["desc"]["pt"] and c["desc"]["en"], c["code"])
            self.assertIn(c["family"], {f[0] for f in nt.FAMILIES})
            self.assertTrue(all(b in nt.BY_CODE for b in c["base"]))

    def test_aliases_resolve_case_insensitively(self):
        self.assertEqual(nt.resolve("levloan"), "PRIVCRED")
        self.assertEqual(nt.resolve("EM"), "EMD")
        self.assertEqual(nt.resolve("FX"), "FXKEY")
        self.assertEqual(nt.resolve("NEWPE"), "PE")
        self.assertIsNone(nt.resolve("NOPE"))


class Dictionary(unittest.TestCase):
    def setUp(self):
        nt.dict_scores.cache_clear()

    def codes(self, title, summary=None, topics=()):
        return {c for c, _, _ in nt.dict_scores(title, summary, tuple(topics))}

    def test_headline_terms_pt_and_en(self):
        self.assertIn("OILMARKET", self.codes("Petróleo sobe com corte da Opep+"))
        self.assertIn("OILMARKET", self.codes("Oil prices jump as OPEC+ extends cuts"))
        self.assertIn("MNA", self.codes("Empresa anuncia aquisição de rival"))
        self.assertIn("PRIVCRED", self.codes("Blackstone raises record private credit fund"))
        self.assertIn("PE", self.codes("Blackstone raises record private credit fund"))
        self.assertIn("ESGBOND", self.codes("Emissões de títulos verdes batem recorde"))
        self.assertIn("AIR", self.codes("Azul e Gol: taxa de ocupação sobe"))

    def test_accents_and_case_are_folded_and_words_have_edges(self):
        self.assertIn("ECO", self.codes("INFLAÇÃO surpreende"))
        self.assertNotIn("CMD", self.codes("Goldman muda recomendação"))       # 'gold' inside a word
        self.assertNotIn("CMD", self.codes("Atleta leva a Bola de Ouro"))       # excluded phrase

    def test_a_single_lead_word_is_not_enough(self):
        self.assertNotIn("CHONITE", self.codes("Vale sobe", "O banco citou a demanda da China."))
        self.assertIn("CHONITE", self.codes("Vale sobe", "Demanda da China, yuan e Pequim pesam; Xangai cai."))

    def test_topic_bonus_with_a_lead_word(self):
        self.assertNotIn("FXKEY", self.codes("Mercado fecha", "o dólar recua"))
        self.assertIn("FXKEY", self.codes("Mercado fecha", "o dólar recua", ["cambio"]))

    def test_acronyms_are_case_sensitive(self):
        self.assertIn("UK", self.codes("UK inflation eases"))
        self.assertNotIn("UK", self.codes("uk"))
        self.assertIn("MNA", self.codes("M&A activity in Brazil picks up"))

    def test_need_and_base(self):
        self.assertNotIn("CNS", self.codes("Canadian wildfires spread"))
        self.assertIn("CNS", self.codes("Toronto stocks close at record"))
        cls = nt.classify({"key": "k", "title": "Oil prices jump as OPEC+ extends cuts", "summary": None, "topics": []})
        self.assertEqual(cls["NRGMARKET"]["via"], "dict")
        self.assertTrue(cls["NRGMARKET"]["base"])


class Classify(Base):
    def setUp(self):
        super().setUp()
        _isolation.ai_consent(True)
        self.addCleanup(_isolation.ai_consent, False)

    def run_batch(self, answer=None, stop="end_turn", body=None):
        sent = []

        def call(feature, req, ref=None, **kw):
            sent.append((feature, req))
            if answer is not None:
                return _reply(answer, stop)
            ids = re.findall(r'<item id="(i\d+)">', req["messages"][0]["content"])
            return _reply({"items": [{"id": i, "channels": [{"code": "ECO", "confidence": 0.8}]} for i in ids]}, stop)
        with mock.patch.object(ai, "_key", return_value="k"), mock.patch.object(ai, "call", side_effect=call):
            out = nt.h_classify(body or {})
        return out, sent

    def test_sends_only_unclassified_titles_and_leads_with_a_closed_schema(self):
        out, sent = self.run_batch()
        self.assertEqual(len(sent), 1)
        feature, req = sent[0]
        self.assertEqual(feature, "news_themes")
        self.assertEqual(req["model"], ai.cheapest_model())
        content = req["messages"][0]["content"]
        self.assertIn("Prefeitura anuncia nova linha", content)        # the one story no dictionary channel took
        self.assertNotIn("OPEC+", content)                              # dictionary-classified stories stay home
        self.assertNotIn("example.com", content)                        # no links, no bodies
        sch = req["output_config"]["format"]["schema"]
        self.assertEqual(req["output_config"]["format"]["type"], "json_schema")

        def closed(node):
            if isinstance(node, dict):
                if node.get("type") == "object":
                    self.assertIs(node.get("additionalProperties"), False)
                    self.assertEqual(set(node["required"]), set(node["properties"]))
                for v in node.values():
                    closed(v)
            elif isinstance(node, list):
                for v in node:
                    closed(v)
        closed(sch)
        enum = sch["properties"]["items"]["items"]["properties"]["channels"]["items"]["properties"]["code"]["enum"]
        self.assertNotIn("NRGMARKET", enum)
        self.assertEqual(set(enum), {c["code"] for c in nt.CHANNELS if not c["base"]})
        self.assertEqual(out["sent"], 1)
        self.assertEqual(out["classified"], 1)
        self.assertEqual(out["cost"], 0.0021)

    def test_cache_means_never_sent_twice_and_ai_items_show(self):
        self.run_batch()
        out, sent = self.run_batch()
        self.assertEqual(sent, [])
        self.assertEqual(out["sent"], 0)
        ch = nt.h_channel({}, "ECO")
        ai_items = [x for x in ch["items"] if x["via"] == "ai"]
        self.assertEqual([x["key"] for x in ai_items], ["fx:14"])
        self.assertEqual(ai_items[0]["confidence"], 0.8)
        self.assertTrue(any(x["via"] == "dict" for x in ch["items"]))

    def test_empty_and_invalid_answers_are_cached_too(self):
        out, _ = self.run_batch(answer={"items": []})
        self.assertEqual((out["sent"], out["classified"], out["empty"]), (1, 0, 1))
        out, sent = self.run_batch()
        self.assertEqual(sent, [])
        self.items.append({**self.items[-1], "key": "fx:15", "title": "Câmara aprova nome de rua"})
        with mock.patch.object(ai, "_key", return_value="k"), \
                mock.patch.object(ai, "call", return_value={"content": [{"type": "text", "text": "not json"}], "_cost": 0.001, "stop_reason": "end_turn"}):
            out = nt.h_classify({})
        self.assertEqual(out["error"], "invalid_json")
        self.assertIn(nt._h("fx:15"), nt.ai_cache())

    def test_parse_drops_unknown_ids_codes_and_clamps(self):
        got = nt.parse(json.dumps({"items": [
            {"id": "i1", "channels": [{"code": "ECO", "confidence": 3}, {"code": "XYZ", "confidence": 0.9}, {"code": "ECO", "confidence": 0.1},
                                      {"code": "NRGMARKET", "confidence": 0.9}, {"code": "UK", "confidence": -1},
                                      {"code": "TA", "confidence": 0.7}, {"code": "CMD", "confidence": 0.6}]},
            {"id": "i9", "channels": [{"code": "ECO", "confidence": 0.9}]}]}), {"i1": "a"})
        self.assertEqual(got, {"a": [["ECO", 1.0], ["UK", 0.0], ["TA", 0.7]]})

    def test_low_confidence_is_not_in_the_channel(self):
        self.run_batch(answer={"items": [{"id": "i1", "channels": [{"code": "LUX", "confidence": 0.3}]}]})
        self.assertEqual(nt.h_channel({}, "LUX")["items"], [])

    def test_daily_ceiling(self):
        many = [{**self.items[-1], "key": f"z:{i}", "title": f"Nota municipal número {i}"} for i in range(60)]
        self.items = self.items + many
        out, sent = self.run_batch()
        self.assertEqual(out["sent"], nt.BATCH)
        store.kv_set(nt.KV_DAY + nt._today(), json.dumps({"items": nt.DAILY_ITEMS - 5}))
        out, sent = self.run_batch()
        self.assertEqual(out["sent"], 5)
        out, sent = self.run_batch()
        self.assertIn("disabled", out)
        self.assertEqual(sent, [])

    def test_limit_and_one_batch_at_a_time(self):
        many = [{**self.items[-1], "key": f"y:{i}", "title": f"Aviso {i}"} for i in range(10)]
        self.items = self.items + many
        out, _ = self.run_batch(body={"limit": 3})
        self.assertEqual(out["sent"], 3)
        self.assertTrue(nt._batch_lock.acquire(blocking=False))
        try:
            out, sent = self.run_batch()
        finally:
            nt._batch_lock.release()
        self.assertTrue(out.get("busy"))
        self.assertEqual(sent, [])


class Disabled(Base):
    def test_without_key(self):
        with mock.patch.object(ai, "_key", side_effect=ValueError("sem chave / no key")), \
                mock.patch.object(ai, "call", side_effect=AssertionError("no call")):
            self.assertEqual(nt.h_classify({}), {"disabled": "sem chave / no key"})
            d = nt.h_directory({})
        self.assertFalse(d["ai"]["available"])
        self.assertEqual(d["ai"]["reason"], "sem chave / no key")
        self.assertGreater(sum(c["n"] for c in d["channels"]), 0)     # the dictionary still works

    def test_without_consent(self):
        _isolation.ai_consent(False)
        with mock.patch.object(ai, "_key", return_value="k"), mock.patch.object(ai, "call", side_effect=AssertionError("no call")):
            out = nt.h_classify({})
            br = nt.h_brief({"code": "ECO"})
        self.assertIn("disabled", out)
        self.assertIn("disabled", br)

    def test_fixtures_mode_needs_no_network_nor_model(self):
        self.feed.stop()                                                   # the module's own fixtures path
        with mock.patch.object(config, "MODE", "fixtures"), mock.patch.object(ai, "call", side_effect=AssertionError("no call")), \
                mock.patch("personalbb_worker.newspages.stories", side_effect=AssertionError("no feed")):
            d = nt.h_directory({})
            self.assertEqual(d["mode"], "fixtures")
            self.assertIn("fixtures", d["ai"]["reason"])
            self.assertIn("disabled", nt.h_classify({}))
            ch = nt.h_channel({"hours": "24"}, "OILMARKET")
        self.assertEqual([x["key"] for x in ch["items"]], ["fx:2", "fx:3"])
        counts = {c["code"]: c["n"] for c in d["channels"]}
        self.assertGreaterEqual(counts["OILMARKET"], 2)
        self.assertGreaterEqual(counts["NRGMARKET"], counts["OILMARKET"])


class Brief(Base):
    def setUp(self):
        super().setUp()
        _isolation.ai_consent(True)
        self.addCleanup(_isolation.ai_consent, False)

    def run_brief(self, body, bullets=None):
        sent = []

        def call(feature, req, ref=None, **kw):
            sent.append((feature, req))
            return _reply({"bullets": bullets if bullets is not None else
                           [{"text": "Opep+ estende cortes; Brent sobe.", "ids": ["n1", "n9"]}, {"text": "  ", "ids": []},
                            {"text": "Petrobras compra fatia.", "ids": ["n2"]}]}, cost=0.01)
        with mock.patch.object(ai, "_key", return_value="k"), mock.patch.object(ai, "call", side_effect=call):
            return nt.h_brief(body), sent

    def test_on_click_cached_and_cited(self):
        out, sent = self.run_brief({"code": "OILMARKET", "hours": 24})
        self.assertEqual(sent[0][0], "news_theme_brief")
        self.assertEqual(len(out["bullets"]), 2)
        self.assertEqual(out["bullets"][0]["ids"], ["n1"])                 # n9 was never sent
        self.assertEqual({x["id"] for x in out["items"]}, {"n1", "n2"})
        self.assertFalse(out["cached"])
        again, sent = self.run_brief({"code": "OILMARKET", "hours": 24})
        self.assertEqual(sent, [])
        self.assertTrue(again["cached"])
        self.assertEqual(again["cost"], 0.0)
        with mock.patch.object(ai, "_key", side_effect=ValueError("sem chave / no key")):
            old = nt.h_brief({"code": "OILMARKET"})
        self.assertTrue(old["cached"])
        self.assertIsNotNone(nt.h_channel({}, "OILMARKET")["brief"])

    def test_bad_requests(self):
        with self.assertRaises(ValueError):
            nt.h_brief({"code": "ECO", "hours": 5})
        with self.assertRaises(LookupError):
            self.run_brief({"code": "NOPE"})
        with self.assertRaises(ValueError):
            self.run_brief({"code": "LUX"})                                    # nothing in the channel
        with self.assertRaises(ValueError):
            self.run_brief({"code": "OILMARKET"}, bullets=[])


class Custom(Base):
    def test_save_list_match_delete(self):
        d = nt.custom_save({"name": "Minha energia", "terms": "Opep; barris", "base": ["OILMARKET"], "tickers": "petr4", "mode": "any"})
        self.assertEqual(d["id"], "MINHAENERG")
        self.assertEqual(d["tickers"], ["PETR4"])
        self.assertEqual([x["id"] for x in nt.h_custom_list({})["custom"]], ["MINHAENERG"])
        items = nt.h_custom_items({}, "MINHAENERG")["items"]
        self.assertEqual({x["key"] for x in items}, {"fx:2", "fx:3"})
        d = nt.custom_save({"id": "MINHAENERG", "name": "Minha energia", "terms": ["Opep"], "tickers": ["PETR4"], "mode": "all"})
        self.assertEqual(nt.h_custom_items({}, "MINHAENERG")["items"], [])   # no story has both
        nt.custom_delete({"id": "MINHAENERG"})
        with self.assertRaises(LookupError):
            nt.h_custom_items({}, "MINHAENERG")

    def test_validation(self):
        for body in ({"name": ""}, {"name": "x"}, {"name": "x", "base": ["NOPE"]}, {"name": "x", "tickers": ["$$"]},
                     {"name": "x", "id": "bad id", "terms": "a"}):
            with self.assertRaises(ValueError, msg=body):
                nt.custom_save(body)

    def test_exclude_terms(self):
        nt.custom_save({"id": "OIL2", "name": "Oil", "terms": "oil; petróleo; pré-sal", "exclude": "Petrobras"})
        self.assertEqual([x["key"] for x in nt.h_custom_items({}, "OIL2")["items"]], ["fx:2"])

    def test_directory_shows_custom_only_with_personal_permission(self):
        nt.custom_save({"id": "MYC", "name": "Mine", "terms": "Copom"})
        with mock.patch.object(ai, "_key", side_effect=ValueError("no key")):
            self.assertEqual([d["id"] for d in nt.h_directory({})["custom"]], ["MYC"])
            with ai_exposure.model_call(False):
                self.assertEqual(nt.h_directory({})["custom"], [])
            with ai_exposure.model_call(True):
                self.assertEqual(nt.h_directory({})["custom"][0]["n"], 1)


class Routes(Base):
    def test_patterns(self):
        self.assertIs(_route(nt.ROUTES_GET, "/api/newsthemes")[1], nt.h_directory)
        self.assertIs(_route(nt.ROUTES_GET, "/api/newsthemes/custom")[1], nt.h_custom_list)
        self.assertIs(_route(nt.ROUTES_GET, "/api/newsthemes/custom/ABC1")[1], nt.h_custom_items)
        self.assertEqual(_route(nt.ROUTES_GET, "/api/newsthemes/OILMARKET")[1:], (nt.h_channel, ("OILMARKET",)))
        self.assertIsNone(_route(nt.ROUTES_GET, "/api/newsthemes/../x"))
        for p in ("/api/newsthemes/classify", "/api/newsthemes/brief", "/api/newsthemes/custom", "/api/newsthemes/custom/delete"):
            self.assertIsNotNone(_route(nt.ROUTES_POST, p), p)

    def test_channel_by_alias_query_and_via(self):
        with mock.patch.object(ai, "_key", side_effect=ValueError("no key")):
            a = nt.h_channel({}, "LEVLOAN")
            self.assertEqual(a["channel"]["code"], "PRIVCRED")
            self.assertEqual([x["key"] for x in a["items"]], ["fx:4"])
            self.assertEqual(nt.h_channel({"q": "brent"}, "OILMARKET")["total"], 1)
            self.assertEqual(nt.h_channel({"via": "ai"}, "OILMARKET")["items"], [])
            it = nt.h_channel({}, "OILMARKET")["items"][0]
            for k in ("key", "title", "url", "summary", "publisher", "via", "confidence", "terms", "channels", "tickers"):
                self.assertIn(k, it)
            with self.assertRaises(LookupError):
                nt.h_channel({}, "NOPE")
            with self.assertRaises(ValueError):
                nt.h_channel({"hours": "1"}, "ECO")

    def test_directory_shape_and_preview(self):
        _isolation.ai_consent(True)
        self.addCleanup(_isolation.ai_consent, False)
        with mock.patch.object(ai, "_key", return_value="k"), mock.patch.object(ai, "call", side_effect=AssertionError("no call")):
            d = nt.h_directory({"hours": "72"})
        self.assertEqual(len(d["channels"]), len(nt.CHANNELS))
        self.assertTrue(d["ai"]["available"])
        self.assertEqual(d["ai"]["pending"], 1)
        self.assertEqual(d["ai"]["next"]["items"], 1)
        self.assertGreater(d["ai"]["next"]["worst_usd"], 0)
        self.assertLess(d["ai"]["next"]["worst_usd"], 0.05)


class Themed(Base):
    """The themed TOP pages: every story once, ranked block first, sections by channel / region / words."""

    def test_every_theme_lists_each_story_once(self):
        for theme, spec in nt.THEMES.items():
            got = nt.themed(theme, 72, {})
            keys = [x["key"] for x in got["top"]] + [x["key"] for sec in got["sections"] for x in sec["items"]]
            self.assertEqual(len(keys), len(set(keys)), theme)
            self.assertEqual(got["code"], spec["code"])
            self.assertEqual([s["id"] for s in got["sections"]], [s[0] for s in spec["sections"]])
            self.assertEqual(got["total"], sum(s["total"] for s in got["sections"]), theme)

    def test_commodity_and_economy_stories_land_in_their_pages(self):
        cm = nt.themed("cm", 72, {})
        self.assertIn("fx:2", [x["key"] for x in cm["top"]])
        self.assertEqual(next(x["section"] for x in cm["top"] if x["key"] == "fx:2"), "energy")
        eco = nt.themed("eco", 72, {})
        self.assertIn("fx:1", [x["key"] for x in eco["top"]])
        self.assertNotIn("fx:14", [x["key"] for x in eco["top"]])

    def test_search_and_unknown_theme(self):
        got = nt.themed("eco", 72, {"q": "copom"})
        self.assertEqual([x["key"] for x in got["top"]], ["fx:1"])
        with self.assertRaises(LookupError):
            nt.themed("nope", 72, {})

    def test_route_does_not_collide_with_channels(self):
        _pat, fn, groups = _route(nt.ROUTES_GET, "/api/newsthemes/top/eco")
        self.assertIs(fn, nt.h_themed)
        self.assertEqual(groups, ("eco",))
        with mock.patch.object(config, "MODE", "fixtures"):
            self.assertEqual(fn({"hours": "24"}, "eco")["hours"], 24)


if __name__ == "__main__":
    unittest.main()
