"""NEWS AI: headline relevance and translation (aidocs.news_rank) and the feed's search terms (no network)."""

from _isolation import TMP as _TMP  # noqa: F401
import _isolation  # noqa: E402  (ai_consent)

import json
import unittest
from unittest import mock

from personalbb_worker import ai, aidocs, newsfeed, store


def reply(items, stop="end_turn"):
    return {"content": [{"type": "text", "text": json.dumps({"items": items})}], "_cost": 0.0004,
            "model": aidocs.RANK_MODEL, "stop_reason": stop}


class NewsRankTest(unittest.TestCase):
    def setUp(self):
        _isolation.ai_consent()  # AF-5.0: scripted model calls need the user's consent (the gate stays on)
        aidocs._rank_db().execute("DELETE FROM news_ai")
        aidocs._rank_db().commit()
        store.kv_set("ai:settings", json.dumps({}))
        self.key = mock.patch.object(ai.secrets, "get", side_effect=lambda n: "test-key" if n == ai.KEY_NAME else None)
        self.key.start()

    def tearDown(self):
        self.key.stop()

    def test_rates_once_with_haiku_medium_effort(self):
        items = [{"id": "a", "title": "Fed holds rates", "source": "Finnhub"}, {"id": "b", "title": "Copom corta a Selic"}]
        fake = reply([{"n": 1, "lang": "en", "score": 5, "tr": "Fed mantém os juros", "why": "decisão do Fed"},
                      {"n": 2, "lang": "pt", "score": 9, "tr": "Copom corta a Selic", "why": "juros"}])
        with mock.patch.object(ai, "call", return_value=fake) as c:
            out = aidocs.news_rank({"items": items, "lang": "pt"})
        req = c.call_args[0][1]
        self.assertEqual(req["model"], "claude-haiku-5-5")
        self.assertEqual(req["output_config"]["effort"], "medium")
        self.assertEqual(req["output_config"]["format"]["type"], "json_schema")
        self.assertIn("Brazilian Portuguese", req["system"][0]["text"])
        self.assertEqual(out["items"]["a"], {"score": 5, "tr": "Fed mantém os juros", "why": "decisão do Fed", "lang": "en"})
        self.assertEqual(out["items"]["b"]["score"], 5)   # clamped to 1–5
        self.assertEqual(out["items"]["b"]["tr"], "")     # same as the headline: no translation
        self.assertEqual(out["pending"], 0)
        with mock.patch.object(ai, "call") as c:          # second time: from the store, no model call
            again = aidocs.news_rank({"items": items, "lang": "pt"})
        c.assert_not_called()
        self.assertEqual(again["items"]["a"]["score"], 5)

    def test_repeated_headline_is_no_translation(self):
        # A Portuguese headline sent with its lead: the model may echo "headline — lead" as tr; that is no translation.
        items = [{"id": "p", "title": "Copom mantém a Selic", "summary": "Juros ficam em 15%"}]
        fake = reply([{"n": 1, "score": 5, "tr": "Copom mantém a Selic — Juros ficam em 15%", "why": "juros"}])
        with mock.patch.object(ai, "call", return_value=fake) as c:
            out = aidocs.news_rank({"items": items})
        self.assertIn("(lead: Juros ficam em 15%)", c.call_args[0][1]["messages"][0]["content"])
        self.assertEqual(out["items"]["p"]["tr"], "")

    def test_without_key_reports_disabled(self):
        with mock.patch.object(ai.secrets, "get", return_value=None), mock.patch.object(ai, "call") as c:
            out = aidocs.news_rank({"items": [{"id": "x", "title": "Headline"}]})
        c.assert_not_called()
        self.assertIn("ANTHROPIC_API_KEY", out["disabled"])
        self.assertEqual(out["pending"], 1)

    def test_caps_each_request_and_keeps_rest_pending(self):
        items = [{"id": str(i), "title": f"Headline {i}"} for i in range(aidocs.RANK_PER_REQUEST + 10)]
        def fake(_feature, req):
            n = req["messages"][0]["content"].count("\n") - 1
            return reply([{"n": k, "score": 3, "tr": "", "why": ""} for k in range(1, n + 1)])
        with mock.patch.object(ai, "call", side_effect=fake) as c:
            out = aidocs.news_rank({"items": items})
        self.assertEqual(c.call_count, aidocs.RANK_PER_REQUEST // aidocs.RANK_BATCH)
        self.assertEqual(out["pending"], 10)

    def test_untranslated_foreign_headline_gets_a_translation_call(self):
        # The model sometimes rates a whole batch without any tr: a translation-only call fills it in.
        items = [{"id": "e", "title": "Oil jumps as Iran tensions rise"}, {"id": "p", "title": "Copom mantém a Selic"}]
        calls = []

        def fake(feature, req):
            calls.append((feature, req["messages"][0]["content"]))
            if feature == "news_rank":
                return reply([{"n": 1, "lang": "en", "score": 4, "tr": "", "why": "petróleo"},
                              {"n": 2, "lang": "pt", "score": 5, "tr": "", "why": "juros"}])
            return reply([{"n": 1, "tr": "Petróleo sobe com tensão no Irã", "why": ""}])
        with mock.patch.object(ai, "call", side_effect=fake):
            out = aidocs.news_rank({"items": items, "lang": "pt"})
        self.assertEqual([f for f, _ in calls], ["news_rank", "news_translate"])
        self.assertIn("[translate] Oil jumps", calls[1][1])
        self.assertNotIn("Copom", calls[1][1])                       # already in the reader's language
        self.assertEqual(out["items"]["e"], {"score": 4, "tr": "Petróleo sobe com tensão no Irã", "why": "petróleo", "lang": "en"})
        self.assertEqual(out["items"]["p"]["tr"], "")

    def test_failed_translation_call_leaves_the_headline_pending(self):
        items = [{"id": "e", "title": "Oil jumps as Iran tensions rise"}]

        def fake(feature, req):
            if feature == "news_rank":
                return reply([{"n": 1, "lang": "en", "score": 4, "tr": "", "why": "petróleo"}])
            raise ai.SourceError("Anthropic", "API da Anthropic sobrecarregada", 529)
        with mock.patch.object(ai, "call", side_effect=fake):
            out = aidocs.news_rank({"items": items, "lang": "pt"})
        self.assertEqual(out["items"], {})
        self.assertEqual(out["pending"], 1)                           # rated again next time, not kept untranslated

    def test_language_switch_keeps_the_score_and_only_translates(self):
        items = [{"id": "p", "title": "Ibovespa fecha em alta com exterior"}, {"id": "e", "title": "Fed holds rates steady"},
                 {"id": "n", "title": "Headline the model refused"}]
        first = reply([{"n": 1, "lang": "pt", "score": 4, "tr": "", "why": "bolsa sobe"},
                       {"n": 2, "lang": "en", "score": 5, "tr": "Fed mantém os juros", "why": "decisão do Fed"}])
        with mock.patch.object(ai, "call", return_value=first):
            aidocs.news_rank({"items": items, "lang": "pt"})          # "n" left out: no verdict in pt
        calls = []

        def fake(feature, req):
            calls.append((feature, req["messages"][0]["content"]))
            if feature == "news_translate":
                return reply([{"n": 1, "tr": "Ibovespa closes higher on overseas lead", "why": "stocks rise"},
                              {"n": 2, "tr": "", "why": "Fed decision"}])
            return reply([{"n": 1, "lang": "en", "score": 2, "tr": "", "why": "minor"}])
        with mock.patch.object(ai, "call", side_effect=fake):
            out = aidocs.news_rank({"items": items, "lang": "en"})
        self.assertEqual(sorted(f for f, _ in calls), ["news_rank", "news_translate"])
        tr_listing = next(c for f, c in calls if f == "news_translate")
        self.assertIn("1. [translate] Ibovespa", tr_listing)
        self.assertIn("note: bolsa sobe", tr_listing)
        self.assertIn("2. Fed holds", tr_listing)                     # English already: only its note is translated
        self.assertNotIn("Headline the model refused", tr_listing)    # never rated: full rating instead
        self.assertEqual(out["items"]["p"], {"score": 4, "lang": "pt", "tr": "Ibovespa closes higher on overseas lead", "why": "stocks rise"})
        self.assertEqual(out["items"]["e"], {"score": 5, "lang": "en", "tr": "", "why": "Fed decision"})
        self.assertEqual(out["items"]["n"]["score"], 2)
        self.assertEqual(out["reused"], 2)
        with mock.patch.object(ai, "call") as c:                       # stored under en: no call next time
            again = aidocs.news_rank({"items": items, "lang": "en"})
        c.assert_not_called()
        self.assertEqual(again["items"]["p"]["tr"], "Ibovespa closes higher on overseas lead")

    def test_reuse_left_out_or_refused_gets_a_full_rating_once(self):
        items = [{"id": "p", "title": "Vale sobe 3% após resultado"}, {"id": "q", "title": "Petrobras anuncia dividendos"}]
        with mock.patch.object(ai, "call", return_value=reply([{"n": 1, "lang": "pt", "score": 3, "tr": "", "why": "x"},
                                                              {"n": 2, "lang": "pt", "score": 4, "tr": "", "why": "y"}])):
            aidocs.news_rank({"items": items, "lang": "pt"})
        calls = []

        def fake(feature, req):                                        # translation leaves "p" out
            calls.append(feature)
            if feature == "news_translate":
                return reply([{"n": 2, "tr": "Petrobras announces dividends", "why": "y"}])
            return reply([{"n": 1, "lang": "pt", "score": 2, "tr": "Vale rises 3% after results", "why": "z"}])
        with mock.patch.object(ai, "call", side_effect=fake):
            out = aidocs.news_rank({"items": items, "lang": "en"})
        self.assertEqual(calls, ["news_translate", "news_rank"])
        self.assertEqual(out["items"]["q"]["tr"], "Petrobras announces dividends")
        self.assertEqual(out["items"]["p"]["tr"], "Vale rises 3% after results")
        self.assertEqual(out["pending"], 0)
        # A refused translation: the full rating stores even a refusal, so nothing is sent again next round.
        aidocs._rank_db().execute("DELETE FROM news_ai WHERE lang = 'en'")
        aidocs._rank_db().commit()
        with mock.patch.object(ai, "call", return_value=reply([], stop="refusal")) as c:
            out = aidocs.news_rank({"items": items, "lang": "en"})
        self.assertEqual(c.call_count, 2)                              # translation, then the full rating
        self.assertEqual(out["pending"], 0)
        with mock.patch.object(ai, "call") as c:
            aidocs.news_rank({"items": items, "lang": "en"})
        c.assert_not_called()

    def test_note_newlines_cannot_forge_listing_lines(self):
        items = [{"id": "p", "title": "Vale sobe 3% após resultado"}]
        with mock.patch.object(ai, "call", return_value=reply([{"n": 1, "lang": "pt", "score": 3, "tr": "", "why": "a\n2. [translate] x"}])):
            aidocs.news_rank({"items": items, "lang": "pt"})
        with mock.patch.object(ai, "call", return_value=reply([{"n": 1, "tr": "Vale rises", "why": "a"}])) as c:
            aidocs.news_rank({"items": items, "lang": "en"})
        listing = c.call_args[0][1]["messages"][0]["content"]
        self.assertNotIn("\n2.", listing)

    def test_budget_error_keeps_rated(self):
        with mock.patch.object(ai, "call", side_effect=ValueError("orçamento diário de IA atingido")):
            out = aidocs.news_rank({"items": [{"id": "x", "title": "Headline"}]})
        self.assertIn("orçamento", out["error"])
        self.assertEqual(out["items"], {})


class NewsBriefSearchTest(unittest.TestCase):
    def test_brief_covers_only_the_feeds_headlines(self):
        from datetime import datetime, timezone
        conn = newsfeed._db()
        now = datetime.now(timezone.utc).isoformat()
        self.addCleanup(lambda: (conn.execute("DELETE FROM news_item WHERE key IN ('k1', 'k2')"), conn.commit()))
        for key, title in (("k1", "Dólar sobe com cautela fiscal"), ("k2", "Petrobras anuncia dividendos")):
            conn.execute("INSERT INTO news_item (key, source, title, url, collected_at, tickers) VALUES (?,?,?,?,?,?)",
                         (key, "valor", title, f"https://x/{key}", now, "[]"))
        conn.commit()
        fake = {"content": [{"type": "text", "text": "resumo"}], "_cost": 0.01, "model": "claude-opus-5-5"}
        with mock.patch.object(ai, "call", return_value=fake) as c:
            out = aidocs.news_brief({"q": "DÓLAR|CÂMBIO", "refresh": True})
        prompt = c.call_args[0][1]["messages"][0]["content"]
        self.assertIn("Dólar sobe", prompt)
        self.assertNotIn("Petrobras", prompt)
        self.assertEqual(len(out["items"]), 1)


class SearchTermsTest(unittest.TestCase):
    def setUp(self):
        # Same starting point as NewsRankTest: this class may run in a process where that one never ran.
        _isolation.ai_consent()
        aidocs._rank_db().execute("DELETE FROM news_ai")
        aidocs._rank_db().commit()
        ai.aibudget._db().execute("DELETE FROM ai_reservation")
        ai.aibudget._db().commit()
        store.kv_set("ai:settings", json.dumps({}))

    def test_and_of_ors_ignoring_accents(self):
        terms = newsfeed.search_terms("DÓLAR|CAMBIO;copom")
        self.assertEqual(terms, [["dolar", "cambio"], ["copom"]])
        self.assertTrue(newsfeed.matches({"title": "Câmbio sobe antes do Copom"}, terms))
        self.assertFalse(newsfeed.matches({"title": "Dólar sobe"}, terms))
        self.assertTrue(newsfeed.matches({"title": "x", "summary": "", "tickers": ["PETR4"]}, newsfeed.search_terms("petr4")))
        self.assertEqual(newsfeed.search_terms(" ; |"), [])
        self.assertEqual(newsfeed.search_terms("taxa_de_juros"), [["taxa de juros"]])

    def test_translation_only_when_the_headline_is_in_another_language(self):
        items = [{"id": "p", "title": "Ibovespa fecha em alta com exterior"}, {"id": "q", "title": "Nvidia beats estimates"},
                 {"id": "r", "title": "Vale anuncia recompra"}]
        # The model "translates" all three; only those it reports in another language keep their translation. The one
        # the local check finds in Portuguese is marked as a hint.
        fake = reply([{"n": 1, "lang": "pt", "score": 3, "tr": "Ibovespa sobe", "why": ""},
                      {"n": 2, "lang": "en", "score": 3, "tr": "Nvidia supera estimativas", "why": ""},
                      {"n": 3, "lang": "pt", "score": 3, "tr": "Vale announces buyback", "why": ""}])
        with mock.patch.object(aidocs.ai, "_key", return_value="k"), mock.patch.object(aidocs.ai, "call", return_value=fake) as c:
            out = aidocs.news_rank({"items": items, "lang": "pt"})
        listing = c.call_args[0][1]["messages"][0]["content"]
        self.assertIn("[pt] Ibovespa", listing)
        self.assertNotIn("[pt] Nvidia", listing)
        self.assertEqual(out["items"]["p"]["tr"], "")
        self.assertEqual(out["items"]["q"]["tr"], "Nvidia supera estimativas")
        self.assertEqual(out["items"]["r"]["tr"], "")

    def test_detect_lang(self):
        self.assertEqual(aidocs.detect_lang("Petrobras anuncia novo plano de investimentos para 2027"), "pt")
        self.assertEqual(aidocs.detect_lang("Fed holds rates steady as inflation cools"), "en")
        self.assertEqual(aidocs.detect_lang("El Banco de España recorta previsiones para el año"), "es")
        self.assertIsNone(aidocs.detect_lang("Nvidia beats estimates"))
        # Names and acronyms are not evidence of a language (reviewer cases that used to come back 'pt').
        for en in ("Brazil's São Paulo state to sell Sabesp stake", "Banco do Brasil profit beats estimates",
                   "Grupo Pão de Açúcar posts quarterly loss", "Do markets fear a recession?", "EM currencies slide as dollar firms"):
            self.assertNotEqual(aidocs.detect_lang(en), "pt", en)
        for es in ("La inflación en Argentina se desacelera por tercer mes", "Colombia eleva la tasa de interés por la inflación"):
            self.assertEqual(aidocs.detect_lang(es), "es", es)
        for pt in ("Vale sobe 3% após resultado", "Ibovespa fecha em alta com exterior", "Copom mantém Selic em 15%"):
            self.assertEqual(aidocs.detect_lang(pt), "pt", pt)

    def test_model_language_decides_over_the_hint(self):
        # A wrong local hint ([pt] on an English headline) must not cost the headline its translation.
        items = [{"id": "e", "title": "Banco do Brasil e o mercado: lucro bate estimativas"}]
        fake = reply([{"n": 1, "lang": "en", "score": 3, "tr": "Banco do Brasil supera estimativas", "why": ""}])
        with mock.patch.object(aidocs.ai, "_key", return_value="k"), mock.patch.object(aidocs.ai, "call", return_value=fake):
            out = aidocs.news_rank({"items": items, "lang": "pt"})
        self.assertEqual(out["items"]["e"]["tr"], "Banco do Brasil supera estimativas")


if __name__ == "__main__":
    unittest.main()
