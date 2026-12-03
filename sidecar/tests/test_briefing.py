"""BRIEF: the morning brief (briefing.py). No network and no model: the sections are composed from the module's own
synthetic fixture inputs (fixtures mode is patched in), the model call is mocked."""

import _isolation  # noqa: F401  (throwaway state dir before importing the worker)

import json
import threading
import time
import unittest
from datetime import datetime, timedelta, timezone
from unittest import mock

from personalbb_worker import aiwatch, briefing as B, store

TZ = timezone(timedelta(hours=-3))
NOW = datetime(2026, 12, 3, 7, 30, tzinfo=TZ)


def reset():
    conn = B._db()
    conn.execute("DELETE FROM brief_edition")
    conn.commit()
    aiwatch._db().execute("DELETE FROM ai_inbox")
    aiwatch._db().commit()
    for k in (B.SETTINGS_KEY, B.STATE_KEY):
        store.db().execute("DELETE FROM kv WHERE k=?", (k,))
    store.db().commit()


def body_of(lang="en", s=None, errors=None, prev_tiles=None, **override):
    inp = B.fixture_inputs(NOW)
    inp["tiles"] = inp.pop("signals")
    inp.update(override)
    s = s or B.settings()
    since = B.window(None, NOW, s["window_min_h"], s["window_max_h"])
    return B.compose(inp, s, lang, NOW, since, prev_tiles, errors)


def sec(body, sid):
    return next((x for x in body["sections"] if x["id"] == sid), None)


def refs(section):
    return [p2["ref"] for p in section["paragraphs"] for p2 in p["parts"] if p2.get("ref")]


class Settings(unittest.TestCase):
    def setUp(self):
        reset()

    def test_defaults(self):
        s = B.settings()
        self.assertFalse(s["enabled"])
        self.assertEqual(s["content"], "numbers")
        self.assertEqual([x["id"] for x in s["sections"]], list(B.SECTION_IDS))
        self.assertEqual(s["regions"], list(B.REGIONS))
        self.assertTrue(s["inbox"])
        self.assertFalse(s["include_watch"])

    def test_clean_and_errors(self):
        c = B.clean_settings({"hour": 6, "lang": "en", "regions": ["NA", "BR"], "sections": [{"id": "macro", "on": True}, {"id": "need", "on": False}]})
        self.assertEqual(c["regions"], ["BR", "NA"])                       # canonical order
        self.assertEqual([x["id"] for x in c["sections"]][:2], ["macro", "need"])
        self.assertEqual(len(c["sections"]), len(B.SECTION_IDS))          # missing ones appended, on
        for bad in ({"hour": 24}, {"hour": True}, {"lang": "es"}, {"content": "x"}, {"regions": []}, {"regions": ["XX"]},
                    {"sections": [{"id": "nope"}]}, {"sections": [{"id": "need"}, {"id": "need"}]},
                    {"sections": [{"id": s, "on": False} for s in B.SECTION_IDS]}, {"enabled": "yes"}, {"window_min_h": 1},
                    {"window_min_h": 20, "window_max_h": 12}):
            with self.assertRaises(ValueError, msg=bad):
                B.clean_settings(bad)

    def test_settings_route_persists(self):
        d = B.h_settings({"hour": 5, "regions": ["APAC"]})
        self.assertEqual(d["settings"]["hour"], 5)
        self.assertEqual(B.settings()["regions"], ["APAC"])
        with self.assertRaises(ValueError):
            B.h_settings({"window_min_h": 30})                              # above the stored max (24)


class Pure(unittest.TestCase):
    def setUp(self):
        reset()   # default settings: an earlier class (Settings) may leave its own in the kv

    def test_window(self):
        prev = (NOW - timedelta(hours=14)).isoformat()
        self.assertEqual(B.window(prev, NOW, 10, 24), NOW - timedelta(hours=14))
        self.assertEqual(B.window((NOW - timedelta(hours=2)).isoformat(), NOW, 10, 24), NOW - timedelta(hours=10))   # at least min
        self.assertEqual(B.window((NOW - timedelta(days=3)).isoformat(), NOW, 10, 24), NOW - timedelta(hours=24))    # at most max
        self.assertEqual(B.window(None, NOW, 10, 24), NOW - timedelta(hours=24))

    def test_market_tone_and_words(self):
        q = {"ES=F": {"pct": 0.012}, "NQ=F": {"pct": 0.018}, "^BVSP": {"pct": 0.003}}
        self.assertAlmostEqual(B.market_tone(q, ["BR", "NA"]), 1.1)
        self.assertEqual(B.tone_word(1.1, "en"), "RALLY")
        self.assertEqual(B.tone_word(0.5, "pt"), "FIRMEZA")
        self.assertEqual(B.tone_word(0.0, "en"), "MIXED")
        self.assertEqual(B.tone_word(-0.5, "en"), "SOFTER")
        self.assertEqual(B.tone_word(-2, "en"), "SLIDE")
        self.assertIsNone(B.market_tone({}, ["BR"]))
        q2 = {"^GSPC": {"pct": -0.004}, "^VIX": {"pct": 0.09}}
        self.assertAlmostEqual(B.market_tone(q2, ["NA"]), -0.6)           # cash index fallback, VIX jump −0.2

    def test_hero_word(self):
        themes = [{"label": "Too · few", "sources": ["a", "b"]}, {"label": "Buffett · Warren", "sources": list("abcde"), "keys": ["k1", "k2"]}]
        langs = {"k1": "en", "k2": "en"}
        self.assertEqual(B.hero_word(themes, 0.1, "en", langs), ("BUFFETT", "theme"))
        self.assertEqual(B.hero_word(themes, 0.1, "pt", langs), ("CAUTELA", "tone"))    # an English-only term in a pt edition
        self.assertEqual(B.hero_word(themes, 0.1, "en"), ("MIXED", "tone"))             # language unknown: the mood
        self.assertEqual(B.hero_word(themes, -1.4, "en"), ("SLIDE", "tone"))    # a strong market day names the mood
        self.assertEqual(B.hero_word([], 0.4, "pt"), ("FIRMEZA", "tone"))
        self.assertEqual(B.hero_word([], None, "en"), ("GOOD MORNING", "none"))
        self.assertIsNone(B.theme_word([{"label": "averyveryverylongword · x", "sources": list("abcd")}]))

    def test_hero_word_follows_the_edition_language(self):
        five = list("abcde")
        pib = {"label": "PIB · trimestre", "sources": five, "keys": ["p1", "p2"]}
        langs = {"p1": "pt", "p2": "pt", "e1": "en", "e2": "en"}
        self.assertEqual(B.hero_word([pib], 0.1, "en", langs), ("GDP", "theme"))        # translated, never "PIB" in English
        self.assertEqual(B.hero_word([pib], 0.1, "pt", langs), ("PIB", "theme"))
        self.assertEqual(B.term_word("inflação", "en"), "INFLATION")
        self.assertEqual(B.term_word("Tariffs", "pt"), "TARIFAS")
        self.assertEqual(B.term_word("juros", "en"), "RATES")
        self.assertEqual(B.term_word("Copom", "en"), "COPOM")
        self.assertIsNone(B.term_word("eleições municipais", "en"))                     # Portuguese letters, no translation
        self.assertIsNone(B.term_word("Haddad", "en", ["pt", "pt", "pt", "pt", "pt"]))
        self.assertEqual(B.term_word("Haddad", "en", ["pt", "pt", "pt", "en"]), "HADDAD")   # a quarter in English
        # an untranslatable Portuguese theme falls back to the next one in the edition's language, else the mood
        lula = {"label": "Lula · Congresso", "sources": five, "keys": ["p1", "p2"]}
        nvda = {"label": "Nvidia · chips", "sources": five, "keys": ["e1"]}
        self.assertEqual(B.hero_word([lula], -0.5, "en", langs), ("SOFTER", "tone"))
        self.assertEqual(B.hero_word([lula, nvda], 0.1, "en", langs), ("NVIDIA", "theme"))

    def test_hero_word_prefers_the_lead_story(self):
        five = list("abcde")
        langs = {"a1": "en", "b1": "en", "c1": "en"}
        oil = {"label": "Oil · OPEC", "sources": five, "keys": ["a1"]}
        fed = {"label": "Fed · Powell", "sources": five, "keys": ["b1"]}
        gold = {"label": "Gold · record", "sources": five, "keys": ["c1"]}
        self.assertEqual(B.theme_word([oil, fed], "en", langs), ("OIL", "Oil · OPEC"))
        self.assertEqual(B.theme_word([oil, fed], "en", langs, {"key": "b1", "title": "x"}), ("FED", "Fed · Powell"))      # by key
        lead = {"key": "zz", "title": "Gold hits a record as yields fall", "title_tr": None}
        self.assertEqual(B.hero_word([oil, fed, gold], 0.2, "en", langs, lead), ("GOLD", "theme"))                    # by headline
        self.assertEqual(B.hero_word([oil, fed, gold], 0.2, "pt", {**langs, "a1": "pt"}, lead), ("OURO", "theme"))

    def test_hero_market_line(self):
        q = {"ES=F": {"pct": 0.004}, "NQ=F": {"pct": 0.006}, "^TNX": {"last": 4.2, "chg": 0.05}, "DX-Y.NYB": {"pct": -0.003}}
        self.assertEqual(B.hero_market_line(q, "en"), "Futures higher, Treasuries slip, dollar softer")
        self.assertEqual(B.hero_market_line({"ES=F": {"pct": 0.004}, "NQ=F": {"pct": -0.003}}, "pt"), "Futuros mistos")
        self.assertEqual(B.hero_market_line({"^TNX": {"last": 4.2, "chg": -0.01}}, "en"), "Treasuries steady")
        self.assertIsNone(B.hero_market_line({}, "en"))

    def test_market_parts(self):
        parts = B.market_parts([("S&P 500", {"pct": 0.0042}), ("Dow", {"pct": None}), ("Nasdaq", {"pct": -0.011})], "pt")
        text = "".join(p["text"] for p in parts)
        self.assertEqual(text, "S&P 500 +0,4%, Nasdaq -1,1%.")
        self.assertEqual([p.get("dir") for p in parts if p.get("kind") == "num"], ["up", "down"])
        self.assertEqual(B.market_parts([], "en"), [])

    def test_value_text_and_sentences(self):
        self.assertEqual(B.value_text({"value": 1.538, "unit": "A$", "scale": "B"}, "pt"), "1,54 bi A$")
        self.assertEqual(B.value_text({"value": 1.538, "unit": "A$", "scale": "B"}, "en"), "1.54B A$")
        self.assertEqual(B.value_text({"value": 0.6, "unit": "%"}, "en"), "0.60%")
        self.assertIsNone(B.value_text({"value": None}, "en"))
        self.assertIsNone(B.value_text(None, "en"))
        self.assertEqual(B.first_sentence("Prices rose 2.1% from a year earlier, down from 2.4%. The rest follows here.", "UK inflation"),
                         "Prices rose 2.1% from a year earlier, down from 2.4%.")
        self.assertIsNone(B.first_sentence("UK inflation eases to a low. More", "UK inflation eases to a low"))
        self.assertTrue(B.first_sentence("x " * 300).endswith("…"))

    def test_signed_pct(self):
        self.assertEqual(B.signed_pct(0.0123, "pt"), "+1,2%")
        self.assertEqual(B.signed_pct(-0.004, "en"), "-0.4%")
        self.assertEqual(B.signed_pct(-0.0004, "pt"), "0,0%")  # rounds to zero: no "-0,0%"
        self.assertEqual(B.signed_pct(0.0, "en"), "0.0%")

    def test_surprise(self):
        e = {"country": "AU", "title": ["Balança comercial", "Balance of trade"], "actual": {"value": 1.538, "unit": "A$", "scale": "B"},
             "consensus": {"value": 1.6, "unit": "A$", "scale": "B"}, "prior": {"value": 2.776, "unit": "A$", "scale": "B"}}
        p = B.surprise(e, "en")
        self.assertEqual(p["lead"], "Australia:")
        self.assertEqual("".join(x["text"] for x in p["parts"]), "Balance of trade came in at 1.54B A$, below expectations (1.60B A$; prior 2.78B A$).")
        self.assertEqual(p["parts"][1], {"text": "1.54B A$", "kind": "num", "dir": "down"})
        self.assertIn("acima do esperado", "".join(x["text"] for x in B.surprise({**e, "actual": {"value": 2.0, "unit": "A$", "scale": "B"}}, "pt")["parts"]))
        self.assertEqual("".join(x["text"] for x in B.surprise({**e, "consensus": None, "prior": None}, "en")["parts"]), "Balance of trade came in at 1.54B A$.")
        self.assertIsNone(B.surprise({**e, "actual": None}, "en"))

    def test_level_sentence(self):
        c = {"label": ["Treasury 2A", "UST 2Y"], "cur": 4.12, "unit": "%", "chg": -9, "chg_unit": "bp 1M"}
        self.assertEqual(B.level_sentence(c, "en"), "UST 2Y 4.12% (-9 bp over 1 month)")
        t = {"label": ["Fed", "Fed"], "cur": 0.42, "unit": "tone", "note": "hawkish", "chg": -0.12, "chg_unit": "30d"}
        self.assertEqual(B.level_sentence(t, "pt"), "Fed +0,42, tom duro (-0,12 em 30 dias)")

    def test_lead_in(self):
        base = {"publisher": "P", "outlets": 1, "tickers": [], "cats": [], "group": "press"}
        self.assertEqual(B.lead_in({**base, "alert": True}, "en"), "Central banks:")
        self.assertEqual(B.lead_in({**base, "group": "data"}, "pt"), "Dados:")
        self.assertEqual(B.lead_in({**base, "outlets": 5}, "en"), "Across 5 outlets:")
        self.assertEqual(B.lead_in({**base, "tickers": ["NVDA.US"]}, "en"), "NVDA:")
        self.assertEqual(B.lead_in({**base, "cats": ["energy"]}, "pt"), "Energia:")
        self.assertEqual(B.lead_in(base, "en"), "P:")

    def test_pick_diversity(self):
        items = [{"key": str(i), "publisher": "A" if i < 5 else "B", "rank": {"score": 10 - i}, "outlets": 1, "latest": ""} for i in range(8)]
        got = B.pick(items, 4, set())
        self.assertEqual([x["key"] for x in got], ["0", "1", "5", "6"])
        self.assertEqual([x["key"] for x in B.pick(items, 2, {"0"})], ["1", "2"])

    def test_calendar_rows(self):
        day = "2026-12-03"
        evs = [{"date": day, "country": "US", "importance": 3, "at": f"{day}T13:30:00Z"},
               {"date": day, "country": "JP", "importance": 2, "at": f"{day}T00:30:00Z"},
               {"date": day, "country": "WLD", "importance": 1, "at": f"{day}T02:00:00Z"},
               {"date": "2026-12-02", "country": "US", "importance": 3, "at": "2026-12-02T13:30:00Z"}]
        rows = B.calendar_rows(evs, ["NA"], day)
        self.assertEqual([e["country"] for e in rows], ["WLD", "US"])     # JP outside NA; fewer than 4 → importance 1 too
        self.assertEqual([e["country"] for e in B.calendar_rows(evs, list(B.REGIONS), day)], ["JP", "WLD", "US"])

    def test_calendar_rows_use_the_local_day(self):
        day = "2026-12-03"
        evs = [{"date": "2026-12-04", "country": "CN", "importance": 3, "at": "2026-12-04T01:30:00Z"},   # 22:30 tonight in BRT
               {"date": day, "country": "AU", "importance": 3, "at": f"{day}T00:30:00Z"},              # 21:30 last night in BRT
               {"date": day, "country": "US", "importance": 3, "at": f"{day}T13:30:00Z"},
               {"date": day, "country": "BR", "importance": 3, "at": None, "time_known": False}]
        got = B.calendar_rows(evs, list(B.REGIONS), day, TZ)
        self.assertEqual([e["country"] for e in got], ["US", "BR", "CN"])
        self.assertEqual([e["country"] for e in B.calendar_rows(evs, list(B.REGIONS), day)], ["AU", "US", "BR"])  # no tz: own dates

    def test_calendar_source_reaches_tomorrow(self):
        with mock.patch("personalbb_worker.econcal.h_calendar", return_value={"events": []}) as cal:
            B._src_calendar({"now": NOW})
        self.assertEqual(cal.call_args[0][0], {"from": "2026-12-02", "to": "2026-12-04", "region": "GLOBAL"})

    def test_chart_payload(self):
        sp = {"node": "cong", "title": "Brent e WTI", "title_en": "Brent and WTI", "unit": "US$", "unit_en": "US$", "x": ["2026-01", "2026-02"],
              "series": [{"id": "a", "name": "Brent", "name_en": "Brent", "values": [1, 2]}, {"id": "b", "name": "W", "name_en": "W", "values": [None, None]},
                         {"id": "c", "name": "X", "name_en": "X", "values": [3, 4]}], "source": "FRED", "asof": "2026-02"}
        ch = B.chart_payload(sp, "en")
        self.assertEqual([s["id"] for s in ch["series"]], ["a", "c"])      # an empty series is skipped
        self.assertEqual(ch["title"], "Brent and WTI")
        self.assertIsNone(B.chart_payload({"x": [], "series": []}, "en"))


class Compose(unittest.TestCase):
    def setUp(self):
        reset()   # default settings: an earlier class (Settings) may leave its own in the kv

    def test_sections_in_settings_order(self):
        b = body_of()
        self.assertEqual([s["id"] for s in b["sections"]], list(B.SECTION_IDS))
        s = B.settings()
        s["sections"] = [{"id": "macro", "on": True}, {"id": "need", "on": True}] + [{"id": x, "on": False} for x in B.SECTION_IDS if x not in ("macro", "need")]
        self.assertEqual([x["id"] for x in body_of(s=s)["sections"]], ["macro", "need"])

    def test_need_to_know(self):
        b = body_of()
        need = sec(b, "need")
        self.assertEqual(len(need["paragraphs"]), B.NEED_N)
        pubs = [b["items"][p["parts"][0]["ref"] - 1]["publisher"] for p in need["paragraphs"]]
        self.assertTrue(all(pubs.count(p) <= 2 for p in pubs))
        self.assertEqual(need["paragraphs"][0]["lead"], "Central banks:")
        self.assertEqual(need["chart"] if "chart" in need else need.get("chart_node"), "econ_us")
        for p in need["paragraphs"]:
            self.assertEqual(p["kind"], "story")
            self.assertTrue(p["parts"][0].get("ref"))

    def test_items_are_link_targets(self):
        b = body_of()
        ns = [it["n"] for it in b["items"]]
        self.assertEqual(ns, list(range(1, len(ns) + 1)))
        every = {r for s in b["sections"] for r in refs(s)} | {x["ref"] for x in b["hero"]["lines"] if x.get("ref")}
        self.assertTrue(every <= set(ns))
        self.assertTrue(all(len(it["summary"] or "") <= B.SUMMARY_CHARS for it in b["items"]))

    def test_no_story_twice_outside_the_press_roundup(self):
        b = body_of()
        seen = []
        for s in b["sections"]:
            if s["id"] != "press":
                seen += list(dict.fromkeys(refs(s)))
        self.assertEqual(len(seen), len(set(seen)))

    def test_regions_ai_esg_nice(self):
        b = body_of()
        items = {it["n"]: it for it in b["items"]}
        for sid, region in B.SECTION_REGION.items():
            for r in refs(sec(b, sid)):
                self.assertTrue(B.in_region(items[r], region), (sid, items[r]["title"]))
        self.assertTrue(sec(b, "americas")["paragraphs"][0]["lead"] == "Markets:")
        for r in refs(sec(b, "ai")):
            self.assertRegex(items[r]["title"] + " " + (items[r]["summary"] or ""), B.AI_RX)
        for r in refs(sec(b, "esg")):
            self.assertIn("esg", items[r]["cats"])
        titles = [items[r]["title"] for r in refs(sec(b, "nice"))]
        self.assertTrue(titles and all("comet" in t or "Chess" in t for t in titles), titles)

    def test_coming_today_and_macro(self):
        b = body_of()
        today = sec(b, "today")
        self.assertTrue(today["table"]["rows"])
        self.assertEqual(len(today["table"]["cols"]), 6)
        self.assertTrue(any(p["lead"] == "Central banks:" for p in today["paragraphs"]))   # the Copom decision later today
        macro = sec(b, "macro")
        self.assertEqual(macro["paragraphs"][0]["lead"], "Signals today:")                  # no earlier edition: levels
        self.assertTrue(any(p["lead"] == "Australia:" for p in macro["paragraphs"]))
        self.assertTrue(all(p["kind"] == "numbers" for p in macro["paragraphs"]))

    def test_macro_against_previous_tiles(self):
        inp = B.fixture_inputs(NOW)
        prev = [dict(t) for t in inp["signals"]]
        prev[1] = {**prev[1], "value": 4.40}                            # UST 2Y 4.40 → 4.12: −28 bp, beyond 5 bp
        b = body_of(prev_tiles=prev)
        first = sec(b, "macro")["paragraphs"][0]
        self.assertEqual(first["lead"], "Signals:")
        self.assertIn("UST 2Y", first["parts"][0]["text"])

    def test_charts_distinct_and_capped(self):
        b = body_of("pt")
        nodes = [s["chart_node"] for s in b["sections"] if s.get("chart_node")]
        self.assertEqual(len(nodes), len(set(nodes)))
        self.assertLessEqual(len(nodes), B.MAX_CHARTS)
        self.assertEqual(nodes, ["econ_us", "econ_br", "cong"])

    def test_hero(self):
        b = body_of()
        h = b["hero"]
        self.assertEqual(h["word"], "TARIFFS")
        self.assertEqual(len(h["lines"]), 3)
        self.assertEqual(h["lines"][1]["text"], "Futures lower, Treasuries gain, dollar softer")
        self.assertEqual(h["image_ref"], 1)
        self.assertEqual(len(h["spark"]), 60)
        self.assertTrue(all(len(x["text"]) <= B.HEADLINE_CHARS + 1 for x in h["lines"]))

    def test_foreign_headline_is_tagged_or_translated(self):
        b = body_of("en")
        pt_items = [it for it in b["items"] if it["lang"] == "pt"]
        self.assertTrue(pt_items)
        parts = [p2 for s in b["sections"] for p in s["paragraphs"] for p2 in p["parts"] if p2.get("ref") in {i["n"] for i in pt_items}]
        self.assertTrue(all(p2.get("orig") == "pt" for p2 in parts if p2["text"].startswith("FIXTURE")))
        inp = B.fixture_inputs(NOW)
        key = next(s["key"] for s in inp["stories"] if s["lang"] == "pt")
        b2 = body_of("en", translations={key: {"tr": "FIXTURE: translated headline"}})
        it = next(i for i in b2["items"] if i["key"] == key)
        self.assertEqual(it["title_tr"], "FIXTURE: translated headline")

    def test_missing_sources_give_reasons(self):
        b = body_of(stories=[], quotes={}, calendar={}, tiles=[], errors={"stories": "HTTP 503", "calendar": "timed out"})
        need = sec(b, "need")
        self.assertEqual(need["paragraphs"], [])
        self.assertIn("HTTP 503", need["empty_reason"])
        self.assertIn("timed out", sec(b, "today")["empty_reason"])
        self.assertEqual(b["hero"]["word"], "TARIFFS")                     # the theme still names the day
        self.assertFalse(any(x.get("ref") for x in b["hero"]["lines"]))
        self.assertNotIn("chart_node", sec(b, "need"))

    def test_pure(self):
        inp = B.fixture_inputs(NOW)
        snap = json.dumps(inp, sort_keys=True, default=str)
        inp["tiles"] = inp.pop("signals")
        B.compose(inp, B.settings(), "pt", NOW, NOW - timedelta(hours=24), None)
        inp["signals"] = inp.pop("tiles")
        self.assertEqual(json.dumps(inp, sort_keys=True, default=str), snap)


class Gather(unittest.TestCase):
    def setUp(self):
        reset()   # default settings: an earlier class (Settings) may leave its own in the kv

    def test_one_slow_or_broken_source_never_fails_the_others(self):
        def slow(_):
            time.sleep(2)
            return 1
        out, err = B.gather({"ok": lambda c: c + 1, "slow": slow, "bad": lambda c: 1 / 0}, 1, {"slow": 0.2})
        self.assertEqual(out, {"ok": 2})
        self.assertIn("timed out", err["slow"])
        self.assertIn("division", err["bad"])


class AiRewrite(unittest.TestCase):
    def setUp(self):
        reset()   # default settings: an earlier class (Settings) may leave its own in the kv

    def test_apply_ai_drops_bad_refs_and_falls_back(self):
        b = body_of()
        need = sec(b, "need")
        n = refs(need)[0]
        raw = {"hero_word": "wilting!", "lines": ["a", "b", "c"],
               "sections": [{"id": "need", "paragraphs": [{"lead": "China:", "parts": [{"text": "growth slowed", "ref": n}, {"text": " more", "ref": 999}]}]},
                            {"id": "opinion", "paragraphs": [{"lead": "X:", "parts": [{"text": "made up", "ref": 999}]}]},
                            {"id": "macro", "paragraphs": [{"lead": "Made up:", "parts": [{"text": "1%", "ref": 0}]}]}]}
        out = B.apply_ai(b, raw)
        self.assertEqual(out["hero_word"], "WILTING")
        self.assertEqual(out["lines"], ["a", "b", "c"])
        self.assertEqual(out["sections"]["need"][0]["parts"], [{"text": "growth slowed", "ref": n}, {"text": " more"}])
        self.assertEqual(out["dropped"], 2)
        self.assertIn("opinion", out["fallback"])
        self.assertEqual(out["sections"]["opinion"], sec(b, "opinion")["paragraphs"])
        self.assertNotIn("macro", out["sections"])                         # numbers-only sections are never rewritten
        am = out["sections"]["americas"]
        self.assertEqual(am[0], sec(b, "americas")["paragraphs"][0])       # the market line stays deterministic

    def test_ai_pack_has_only_story_sections(self):
        pack = B.ai_pack(body_of())
        ids = [s["id"] for s in pack["sections"]]
        self.assertIn("need", ids)
        self.assertNotIn("macro", ids)
        self.assertNotIn("today", ids)
        self.assertLessEqual(len(json.dumps(pack)), B.AI_INPUT_CHARS)


@mock.patch.object(B.config, "MODE", "fixtures")
class Delivery(unittest.TestCase):
    def setUp(self):
        reset()

    def test_build_save_rev_and_routes(self):
        r1 = B.deliver("manual", "en", now=NOW)
        r2 = B.deliver("manual", "en", now=NOW)
        self.assertEqual((r1["status"], r1["rev"], r2["rev"]), ("built", 1, 2))
        d = B.h_get({"lang": "en"})
        self.assertEqual(d["edition"]["id"], r2["id"])
        self.assertEqual(d["prev_id"], r1["id"])
        self.assertIsNone(d["next_id"])
        self.assertTrue(d["edition"]["body"]["fixture"])
        self.assertEqual([s["id"] for s in d["sections"]], list(B.SECTION_IDS))
        one = B.h_edition({}, str(r1["id"]))
        self.assertEqual(one["edition"]["rev"], 1)
        self.assertEqual(one["next_id"], r2["id"])
        arch = B.h_archive({"lang": "en"})
        self.assertEqual([x["id"] for x in arch["items"]], [r2["id"], r1["id"]])
        self.assertNotIn("body", arch["items"][0])
        self.assertEqual(B.h_latest({"lang": "en"})["id"], r2["id"])
        self.assertIsNone(B.h_latest({"lang": "pt"})["id"])
        self.assertIsNone(B.h_get({"lang": "pt"})["edition"])
        with self.assertRaises(LookupError):
            B.h_get({"id": "9999"})
        with self.assertRaises(ValueError):
            B.h_get({"lang": "de"})
        # nothing filed for a manual build
        self.assertEqual(aiwatch.inbox()["items"], [])
        # charts of the fixture set attached
        self.assertTrue(any(s.get("chart") for s in d["edition"]["body"]["sections"]))

    def test_prune(self):
        with mock.patch.object(B, "MAX_ROWS", 2):
            ids = [B.deliver("manual", "pt", now=NOW)["id"] for _ in range(3)]
        self.assertEqual([x["id"] for x in B.h_archive({})["items"]], ids[:0:-1])

    def test_build_route_wait_and_busy(self):
        d = B.h_build({"wait": True, "lang": "pt", "auto": True})
        self.assertEqual(d["result"]["status"], "built")
        self.assertEqual(d["edition"]["trigger"], "open")
        with B._run_lock:
            with self.assertRaises(B.Busy):
                B.h_build({"wait": True})

    def test_build_in_a_thread(self):
        B.h_build({"lang": "en"})
        for _ in range(200):
            if B.job()["state"] != "running":
                break
            time.sleep(0.05)
        j = B.job()
        self.assertEqual(j["state"], "done", j)
        self.assertIn("save", j["done"])
        self.assertEqual(B.h_get({"lang": "en"})["edition"]["id"], j["id"])

    def test_scheduled_build_files_one_inbox_item(self):
        B.h_settings({"enabled": True, "hour": 7, "lang": "pt"})
        r = B.tick(NOW)
        self.assertEqual(r["status"], "built")
        items = aiwatch.inbox()["items"]
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0]["link"], "BRIEF")
        self.assertTrue(items[0]["title"].startswith("Briefing · "))
        self.assertIsNone(B.tick(NOW + timedelta(minutes=40)))           # done today

    def test_next_at_follows_the_scheduled_build_only(self):
        B.h_settings({"enabled": True, "hour": 7, "lang": "pt"})
        early = NOW.replace(hour=6, minute=30)
        with mock.patch.object(B, "_now", return_value=early):
            B.deliver("open", "pt", now=early)                         # an edition today, but not the scheduled one
            self.assertEqual(B.h_get({"lang": "pt"})["status"]["next_at"], B.hermes.next_at(B.settings(), early, False))
        self.assertIsNotNone(B.tick(NOW))                                 # the scheduler still builds today
        with mock.patch.object(B, "_now", return_value=NOW):
            self.assertEqual(B.h_get({"lang": "pt"})["status"]["next_at"], B.hermes.next_at(B.settings(), NOW, True))
        self.assertIsNone(B.tick(NOW.replace(hour=6)))                    # before the hour

    def test_scheduled_ai_is_off_in_the_test_profile(self):
        B.h_settings({"enabled": True, "content": "ai"})
        with mock.patch.object(B, "ai_rewrite") as rw:
            r = B.deliver("schedule", now=NOW)
        rw.assert_not_called()
        self.assertIn("skipped", r["ai"])

    def test_open_build_never_calls_the_model(self):
        B.h_settings({"content": "ai"})
        with mock.patch.object(B, "ai_rewrite") as rw:
            B.deliver("open", now=NOW)
        rw.assert_not_called()

    def test_ai_route(self):
        eid = B.deliver("manual", "en", now=NOW)["id"]
        with mock.patch.object(B, "ai_ready", return_value="sem chave / no key"):
            d = B.h_ai({"id": eid})
        self.assertEqual(d["disabled"], "sem chave / no key")
        body = B.edition(eid)["body"]
        n = refs(sec(body, "need"))[0]
        answer = {"hero_word": "CALM", "lines": ["x", "y", "z"],
                  "sections": [{"id": "need", "paragraphs": [{"lead": "Rates:", "parts": [{"text": "held", "ref": n}]}]}]}
        from personalbb_worker import ai
        with mock.patch.object(B, "ai_ready", return_value=None), \
                mock.patch.object(ai, "call", return_value={"content": [{"type": "text", "text": json.dumps(answer)}], "_cost": 0.004}) as call, \
                mock.patch.object(ai, "text_of", return_value=json.dumps(answer)):
            d = B.h_ai({"id": eid})
        self.assertEqual(call.call_args[0][0], "brief_edition")
        self.assertIsNone(call.call_args.kwargs.get("feature_class"))
        ed = d["edition"]
        self.assertEqual(ed["ai"]["hero_word"], "CALM")
        self.assertEqual(ed["ai"]["sections"]["need"][0]["lead"], "Rates:")
        self.assertAlmostEqual(ed["cost"], 0.004)
        self.assertTrue(B.h_archive({})["items"][0]["ai_done"])

    def test_start_is_a_no_op_in_a_test_profile(self):
        with mock.patch.object(threading, "Thread") as th:
            B.start()
        th.assert_not_called()


if __name__ == "__main__":
    unittest.main()
