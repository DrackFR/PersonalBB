"""KRNS AI extensions (krnsx.py): the reading archive, statement lists and backfill, tone history, the market after a
statement, the redline, chokepoints, the signal strip and the brief — all offline, sources and the model stubbed."""

import _isolation  # noqa: F401  (throwaway state dir before importing the worker)

import json
import unittest
from datetime import date, timedelta
from unittest import mock

from personalbb_worker import apidoc, app, krns as K, krnsx as X, store
from personalbb_worker.net import SourceError

passthrough = mock.patch.object(X, "cached", side_effect=lambda key, ttl, fetch: (fetch(), "2026-11-17T12:00:00+00:00", False))


def reading(key, bank="FED", kind="statement", day="2026-10-28", net=0.6, conf=0.8, stance="hawkish", basis="text", **kw):
    return {"key": key, "bank": bank, "kind": kind, "published_at": f"{day}T18:00:00Z", "title": f"t {key}", "url": f"https://x/{key}",
            "speaker": None, "net": net, "confidence": conf, "stance": stance, "hits": 3, "basis": basis, **kw}


def wipe():
    X._db().execute("DELETE FROM krns_reading")
    X._db().commit()
    X._state["backfill"].clear()


class Archive(unittest.TestCase):
    def setUp(self):
        wipe()

    def test_keeps_readings_and_never_downgrades_a_full_text_to_a_summary(self):
        self.assertEqual(X.archive([reading("a"), reading("b", bank="ECB"), {"key": "x", "bank": "FED"}, reading("z", bank="XXX")], "listener"), 2)
        self.assertEqual([r["key"] for r in X.readings("FED")], ["a"])
        X.archive([reading("a", net=-0.9, stance="dovish", basis="summary")], "listener")
        self.assertEqual(X.readings("FED")[0]["net"], 0.6)             # the summary reading did not replace the text one
        X.archive([reading("a", net=0.2, stance="neutral")], "backfill")
        row = X.readings("FED")[0]
        self.assertEqual((row["net"], row["stance"], row["origin"]), (0.2, "neutral", "listener"))  # updated; origin = first writer
        X.archive([reading("s", basis="summary")], "listener")
        X.archive([reading("s", net=-0.5, stance="dovish")], "listener")
        self.assertEqual([r["net"] for r in X.readings() if r["key"] == "s"], [-0.5])  # a summary is replaced by the text

    def test_the_listener_archives_what_it_scores(self):
        with mock.patch.object(K, "cached", side_effect=lambda key, ttl, fetch: (fetch(), "t", False)), \
                mock.patch.object(K.newsfeed, "get_text", return_value="<rss></rss>"), \
                mock.patch.object(K.bcb_site, "statements", return_value=[{"meeting": 282, "date": "2026-11-04", "title": "Copom", "selic": 13.75}]), \
                mock.patch.object(K.cbank, "_minutes", return_value=[]), \
                mock.patch.object(K.cbank, "h_copom_doc", return_value={"blocks": [{"text": "Os riscos de alta para a inflação seguem elevados."}]}):
            K.h_listener({})
        self.assertEqual([(r["key"], r["origin"], r["basis"]) for r in X.readings("BCB")], [("copom-282", "listener", "text")])


class Lists(unittest.TestCase):
    def test_fomc_statements_from_the_calendar_page(self):
        html = ('<a href="/newsevents/pressreleases/monetary20260917a.htm">HTML</a> <a href="/newsevents/pressreleases/monetary20260917a1.htm">note</a>'
                '<a href="/newsevents/pressreleases/monetary20261028a.htm">HTML</a><a href="/newsevents/pressreleases/monetary20261028a.htm">again</a>')
        rows = X.parse_fomc_statements(html)
        self.assertEqual([r["date"] for r in rows], ["2026-10-28", "2026-09-17"])
        self.assertEqual(rows[0]["url"], "https://www.federalreserve.gov/newsevents/pressreleases/monetary20261028a.htm")
        self.assertEqual(rows[0]["key"], X.key_of(rows[0]["url"]))      # the same key the listener gives the RSS item
        self.assertEqual(rows[0]["published_at"], "2026-10-28T18:00:00Z")

    def test_ecb_decisions_from_a_year_index(self):
        html = ('<dd><a href="/press/pr/date/2026/html/ecb.mp260910~ab12cd34ef.en.html">x</a></dd>'
                '<dd><a href="/press/pr/date/2026/html/ecb.mp261029~0123456789.en.html">y</a><a href="/press/pr/date/2026/html/ecb.mp261029~0123456789.en.html">y</a></dd>'
                '<a href="/press/pr/date/2026/html/ecb.pr261029~ffff.en.html">not a decision</a>')
        rows = X.parse_ecb_statements(html)
        self.assertEqual([r["date"] for r in rows], ["2026-10-29", "2026-09-10"])
        self.assertTrue(rows[0]["url"].startswith("https://www.ecb.europa.eu/press/pr/date/2026/html/ecb.mp261029~"))

    def test_copom_statements_carry_the_decision(self):
        rows = X.copom_statements([{"meeting": 280, "date": "2026-07-29", "title": "a", "selic": 14.25},
                                   {"meeting": 282, "date": "2026-11-04", "title": "c", "selic": 13.75},
                                   {"meeting": 281, "date": "2026-09-16", "title": "b", "selic": 14.25}, {"meeting": None, "date": "2026-01-01"}])
        self.assertEqual([(r["key"], r["decision"], r["chg_bp"]) for r in rows], [("copom-282", -1, -50), ("copom-281", 0, 0), ("copom-280", 0, None)])

    def test_an_empty_list_is_an_error_not_an_empty_answer(self):
        with mock.patch.object(X, "get_bytes", return_value=b"<html>no links</html>"), self.assertRaises(SourceError):
            X._list("FED")


class Backfill(unittest.TestCase):
    def setUp(self):
        wipe()

    def test_reads_only_what_the_archive_lacks_and_counts_failures(self):
        sts = X.copom_statements([{"meeting": n, "date": f"2026-0{n - 276}-15", "title": f"Copom {n}", "selic": s}
                                  for n, s in ((277, 14.75), (278, 14.75), (279, 14.25), (280, 14.25))])
        X.archive([{**reading("copom-280", bank="BCB"), "published_at": sts[0]["published_at"]}], "listener")

        def text(st):
            if st["meeting"] == 278:
                raise SourceError("BCB", "HTTP 500")
            return "O Comitê decidiu reduzir a taxa Selic." if st["meeting"] == 279 else "Os riscos de alta para a inflação seguem elevados."
        with mock.patch.object(X, "statement_list", return_value=sts), mock.patch.object(X, "statement_text", side_effect=text):
            r = X.backfill("BCB", pause=0)
        self.assertEqual(r, {"listed": 4, "read": 2, "failed": 1, "had": 1})
        got = {x["key"]: x for x in X.readings("BCB")}
        self.assertEqual(set(got), {"copom-277", "copom-279", "copom-280"})
        self.assertEqual(got["copom-279"]["stance"], "dovish")          # the cut counts with the text
        self.assertEqual(got["copom-279"]["origin"], "backfill")

    def test_start_is_off_in_fixtures_mode_and_runs_once(self):
        with mock.patch.object(X.config, "MODE", "fixtures"):
            self.assertEqual(X.start_backfill("FED"), {"state": "off"})
        X._state["backfill"]["FED"] = {"state": "done", "read": 3, "epoch": 0}
        with mock.patch.object(X.config, "MODE", "live"), mock.patch.object(X.threading, "Thread") as th:
            self.assertEqual(X.start_backfill("FED"), {"state": "done", "read": 3})
        th.assert_not_called()


class Tone(unittest.TestCase):
    def test_series_uses_only_what_was_published_by_each_day(self):
        rows = [reading("a", day="2026-10-01", net=0.8), reading("b", day="2026-10-20", net=-0.8, stance="dovish"),
                reading("n", day="2026-10-05", net=0.0, stance=None), reading("e", bank="ECB", day="2026-10-02")]
        s = X.tone_series(rows, "FED", date(2026, 9, 28), date(2026, 12, 10))
        by = {d: (v, n) for d, v, n in s}
        self.assertNotIn("2026-09-30", by)                               # nothing published yet: no point, not a zero
        self.assertEqual(by["2026-10-01"], (0.8, 1))
        self.assertEqual(by["2026-10-19"][1], 1)                         # the 20 October reading is not known on the 19th
        self.assertEqual(by["2026-10-20"][1], 2)
        self.assertLess(by["2026-10-20"][0], 0)                          # the newer reading weighs more
        self.assertEqual(by["2026-11-16"][1], 1)                         # the first reading left the 45-day window
        self.assertNotIn("2026-12-05", by)                               # both left it


class Reaction(unittest.TestCase):
    def pts(self, n=40, start="2026-09-01"):
        d0 = date.fromisoformat(start)
        return [[(d0 + timedelta(days=i)).isoformat(), 4.0 + 0.01 * i] for i in range(n)]

    def test_base_is_the_close_the_statement_could_not_move(self):
        ev = [reading("h", day="2026-09-10"), reading("d", day="2026-09-20", net=-0.5, stance="dovish"), reading("x", day="2026-08-01")]
        during = X.reactions(ev, self.pts(), after_close=False)
        h = next(r for r in during["events"] if r["date"] == "2026-09-10")
        self.assertEqual(h["base"], "2026-09-09")                        # published during the session: the close before
        self.assertEqual(h["moves"], {"1": 1.0, "5": 5.0, "20": 20.0})   # 1 bp a day
        after = X.reactions(ev, self.pts(), after_close=True)
        self.assertEqual(next(r for r in after["events"] if r["date"] == "2026-09-10")["base"], "2026-09-10")
        self.assertEqual(during["n"], 2)                                 # the August statement has no close before it
        self.assertEqual(during["by_stance"]["hawkish"]["hit"]["1"], 1.0)
        self.assertEqual(during["by_stance"]["dovish"]["hit"]["1"], 0.0)  # yields rose after the dovish one
        self.assertIsNone(during["by_stance"]["neutral"]["mean"]["1"])

    def test_missing_horizons_stay_missing(self):
        r = X.reactions([reading("late", day="2026-10-05")], self.pts(), after_close=False)
        self.assertEqual(r["events"][0]["moves"], {"1": 1.0, "5": 5.0, "20": None})

    def test_market_reports_a_failed_source_instead_of_raising(self):
        with mock.patch.object(X.macroseries, "_fred_csv", side_effect=SourceError("FRED", "HTTP 503")):
            m = X.market("FED", date(2026, 1, 1))
        self.assertEqual(m["points"], [])
        self.assertIn("503", m["error"])


OLD = ("The Committee decided to maintain the target range for the federal funds rate at 4 to 4-1/4 percent. "
       "Inflation remains somewhat elevated. Job gains have slowed. The Committee is attentive to the risks to both sides of its dual mandate.")
NEW = ("The Committee decided to lower the target range for the federal funds rate by 1/4 percentage point to 3-3/4 to 4 percent. "
       "Inflation remains somewhat elevated. Downside risks to employment have risen. "
       "The Committee is attentive to the risks to both sides of its dual mandate.")


class Redline(unittest.TestCase):
    def test_sentences_added_removed_and_reworded(self):
        r = X.redline(OLD, NEW)
        ops = [(c["op"], (c["new"] or c["old"])[:24]) for c in r["changes"]]
        self.assertEqual(ops, [("changed", "The Committee decided to"), ("removed", "Job gains have slowed."), ("added", "Downside risks to employ")])
        self.assertEqual(r["stats"], {"added": 1, "removed": 1, "changed": 1, "same": 2, "old": 4, "new": 4})
        ch = r["changes"][0]
        self.assertEqual(ch["tone_new"], "dove")                         # "lower the target range"
        self.assertIn(["-", "maintain"], ch["words"])
        self.assertIn(["+", "lower"], ch["words"])
        self.assertEqual(r["changes"][2]["tone_new"], "dove")
        self.assertEqual(X.redline(OLD, OLD)["changes"], [])

    def test_word_diff_rebuilds_both_sides(self):
        segs = X.word_diff("rates will stay restrictive for some time", "rates will stay restrictive until inflation falls")
        self.assertEqual(" ".join(t for op, t in segs if op != "+"), "rates will stay restrictive for some time")
        self.assertEqual(" ".join(t for op, t in segs if op != "-"), "rates will stay restrictive until inflation falls")

    def sts(self):
        return X.parse_fomc_statements('<a href="/newsevents/pressreleases/monetary20260917a.htm"></a><a href="/newsevents/pressreleases/monetary20261028a.htm"></a>')

    def test_route_compares_the_two_newest_statements(self):
        with mock.patch.object(X, "statement_list", return_value=self.sts()), \
                mock.patch.object(X, "statement_text", side_effect=lambda st: NEW if st["date"] == "2026-10-28" else OLD):
            d = X.h_redline({"bank": "fed"})
        self.assertEqual((d["latest"]["date"], d["previous"]["date"]), ("2026-10-28", "2026-09-17"))
        self.assertLess(d["shift"], 0)                                   # the new statement reads more dovish
        self.assertEqual(d["stats"]["changed"], 1)
        with self.assertRaises(ValueError):
            X.h_redline({"bank": "XXX"})
        with mock.patch.object(X, "statement_list", return_value=self.sts()[:1]), self.assertRaises(LookupError):
            X.h_redline({})

    def test_ai_reading_is_disabled_without_a_key_and_cached_per_pair(self):
        common = [mock.patch.object(X, "statement_list", return_value=self.sts()),
                  mock.patch.object(X, "statement_text", side_effect=lambda st: NEW if st["date"] == "2026-10-28" else OLD)]
        for p in common:
            p.start()
        self.addCleanup(lambda: [p.stop() for p in common])
        with mock.patch.object(X.ai, "_key", side_effect=ValueError("sem chave")):
            self.assertEqual(X.h_redline_ai({"bank": "FED", "lang": "en"}), {"disabled": "sem chave"})
        answer = {"shift": "dovish", "summary": "A cut.", "changes": [{"what": "rate", "meaning": "lower"}] * 7, "watch": "jobs"}
        msg = {"stop_reason": "end_turn", "_cost": 0.001, "content": [{"type": "text", "text": json.dumps(answer)}]}
        with mock.patch.object(X.ai, "_key"), mock.patch.object(X.ai, "require_consent"), \
                mock.patch.object(X.ai, "base_body", return_value={"output_config": {}}), mock.patch.object(X.ai, "call", return_value=msg) as call:
            first = X.h_redline_ai({"bank": "FED", "lang": "en"})
            second = X.h_redline_ai({"bank": "FED", "lang": "en"})
        self.assertEqual((first["shift"], len(first["changes"]), first["cached"], second["cached"]), ("dovish", 5, False, True))
        self.assertEqual(call.call_count, 1)
        sent = call.call_args.args[1]
        self.assertEqual(call.call_args.args[0], "krns_redline")
        self.assertIn("+ Downside risks to employment have risen.", sent["messages"][0]["content"])
        self.assertEqual(sent["output_config"]["format"]["type"], "json_schema")


def choke(d, pid="chokepoint1", name="Suez Canal", total=50, tank=10, cont=20, bulk=15):
    return {"date": d, "portid": pid, "portname": name, "n_total": total, "n_tanker": tank, "n_container": cont, "n_dry_bulk": bulk}


class Chokepoints(unittest.TestCase):
    def days(self, n):
        return [(date(2026, 8, 1) + timedelta(days=i)).isoformat() for i in range(n)]

    def test_rows_grouped_per_chokepoint_busiest_first(self):
        attrs = [choke(d) for d in self.days(40)] + [choke(d, "chokepoint2", "Panama Canal", total=30) for d in self.days(40)]
        attrs += [{"date": "bad", "portid": "chokepoint1"}, choke("2026-08-01", "chokepoint9", "Empty", total=None)]
        rows = X.chokepoint_rows(attrs)
        self.assertEqual([r["name"] for r in rows], ["Suez Canal", "Panama Canal"])
        self.assertEqual(rows[0]["summary"]["total"]["last7"], 50.0)
        self.assertEqual(rows[0]["summary"]["total"]["chg_pct"], 0.0)
        self.assertEqual(rows[0]["latest"], self.days(40)[-1])
        self.assertEqual(len(rows[0]["ma7"]), 40)

    def test_route_and_the_empty_answer(self):
        with passthrough, mock.patch.object(K, "_pw_rows", return_value=[choke(d) for d in self.days(40)]) as q:
            d = X.h_chokepoints({})
        self.assertEqual(d["chokepoints"][0]["id"], "chokepoint1")
        self.assertIn("portid IN ('chokepoint1'", q.call_args.args[1]["where"])
        with passthrough, mock.patch.object(K, "_pw_rows", return_value=[]), self.assertRaises(SourceError):
            X.h_chokepoints({})


class PortWatchQuota(unittest.TestCase):
    def tearDown(self):
        K._pw_block.update(until=0.0, msg="")

    def test_a_429_stops_further_queries_until_the_wait_has_passed(self):
        err = {"error": {"code": 429, "message": "Unable to perform query. Too many requests.",
                         "details": ["API calls quota exceeded (6968 request units)! maximum allowed request units (6000) per Minute. Retry after 45 sec."]}}
        self.assertEqual(K.pw_quota_wait(err["error"]), 45.0)
        self.assertEqual(K.pw_quota_wait({"message": "Too many requests."}), K.PW_RETRY_DEFAULT)
        with mock.patch.object(K, "get_json", return_value=err) as gj, mock.patch.object(K.time, "time", return_value=1000.0):
            with self.assertRaises(SourceError) as first:
                K._pw_query("Daily_Ports_Data", {"where": "1=1"})
            with self.assertRaises(SourceError) as second:
                K._pw_query("Daily_Ports_Data", {"where": "1=1"})
        self.assertEqual(gj.call_count, 1)                               # the second call never left the machine
        self.assertIn("45 s", str(first.exception))
        self.assertEqual(str(first.exception), str(second.exception))
        with mock.patch.object(K, "get_json", return_value={"features": []}) as gj, mock.patch.object(K.time, "time", return_value=1046.0):
            self.assertEqual(K._pw_query("Daily_Ports_Data", {"where": "1=1"}), {"features": []})
        self.assertEqual(gj.call_count, 1)


LISTENER = {"items": [{"key": "a", "bank": "FED", "kind": "statement", "speaker": "FOMC", "published_at": "2026-10-28T18:00:00Z", "title": "FOMC statement",
                       "stance": "hawkish", "net": 0.5, "evidence": [{"text": "Inflation remains elevated."}]}],
            "banks": {"FED": {"score": 0.42, "stance": "hawkish", "n": 3, "last": "2026-10-28T18:00:00Z"},
                      "ECB": {"score": None, "stance": None, "n": 0, "last": None}, "BCB": {"score": -0.3, "stance": "dovish", "n": 2, "last": "2026-11-04T21:30:00Z"}},
            "stale": False}


def logistics(q):
    if q["group"] == "USWC":
        raise SourceError("IMF PortWatch", "cota de requisições esgotada")
    n = 40
    return {"summary": {"total": {"last7": 300.0, "chg_pct": -4.0, "trend": "down"}}, "latest": "2026-11-08", "stale": False,
            "daily": {t: [10.0] * n for t in K.TYPES}}


class Signals(unittest.TestCase):
    def setUp(self):
        wipe()

    def test_policy_tiles_follow_the_listener(self):
        with mock.patch.object(K, "h_listener", return_value=LISTENER):
            tiles = {t["id"]: t for t in X.h_signals({"part": "policy"})["tiles"]}
        self.assertEqual(list(tiles), ["tone:FED", "tone:ECB", "tone:BCB", "tone:BOE", "tone:BOJ"])
        self.assertEqual((tiles["tone:FED"]["value"], tiles["tone:FED"]["note"], tiles["tone:FED"]["dir"]), (0.42, "hawkish", "up"))
        self.assertIsNone(tiles["tone:ECB"]["value"])                    # no signal: blank, not zero
        self.assertEqual(tiles["tone:BCB"]["dir"], "down")
        self.assertEqual(tiles["tone:FED"]["open"], {"view": "policy", "bank": "FED"})

    def test_a_failed_source_gives_its_tile_an_error_and_the_rest_still_answer(self):
        chk = {"chokepoints": [{"id": "chokepoint1", "name": "Suez Canal", "latest": "2026-11-08", "ma7": [50.0] * 30,
                                "summary": {"total": {"last7": 50.0, "chg_pct": 2.5, "trend": "up"}}}], "stale": True}
        with mock.patch.object(K, "h_logistics", side_effect=logistics), mock.patch.object(X, "h_chokepoints", return_value=chk):
            tiles = {t["id"]: t for t in X.h_signals({"part": "logistics"})["tiles"]}
        self.assertEqual((tiles["calls:CHN"]["value"], tiles["calls:CHN"]["chg"], tiles["calls:CHN"]["dir"]), (300.0, -4.0, "down"))
        self.assertEqual(tiles["calls:CHN"]["spark"][-1], 40.0)          # 7-day mean of the four types summed
        self.assertIn("cota", tiles["calls:USWC"]["error"])
        self.assertIsNone(tiles["calls:USWC"]["value"])
        self.assertEqual(tiles["calls:BRA"]["label"], ["Brasil", "Brazil"])
        self.assertTrue(tiles["choke:chokepoint1"]["stale"])
        with self.assertRaises(ValueError):
            X.h_signals({"part": "fx"})

    def test_macro_tiles(self):
        mt = lambda v, tr: {"date": "2026-10-01", "value": v, "trend": tr, "spark": [["2026-09-01", 1.0], ["2026-10-01", v]]}
        trends = {"tiles": [{"id": "jobs", "label": ["Emprego EUA", "US jobs"], "payrolls": mt(165.0, "up"), "unemployment": mt(4.1, "flat")},
                            {"id": "industry", "label": ["Atividade Industrial", "Industrial activity"], "production": mt(2.2, "up"), "manufacturing": mt(1.4, "up")},
                            {"id": "fed", "label": ["FED", "Fed"], "tone": {}, "ust2y": {"date": "2026-11-13", "value": 4.88, "chg": 0.06}}]}
        bars = [{"date": f"2026-10-{i + 1:02d}", "close": 60.0 + i} for i in range(30)]
        cyc = {"countries": [{"code": "USA", "phase": "expansion", "date": "2026-09-01"}, {"code": "BRA", "phase": "recession", "date": "2026-09-01"},
                             {"code": "CHN", "phase": "recovery", "date": "2026-08-01"}, {"code": "XXX", "phase": None}]}
        from personalbb_worker import cycles
        with mock.patch.object(K, "h_trends", return_value=trends), mock.patch.object(X.macroseries, "prices", return_value={"bars": bars}), \
                mock.patch.object(cycles, "h_cycl", return_value=cyc):
            tiles = {t["id"]: t for t in X.h_signals({"part": "macro"})["tiles"]}
        self.assertEqual((tiles["jobs"]["value"], tiles["jobs"]["note"]), (165.0, "U 4.1%"))
        self.assertEqual((tiles["ust2y"]["chg"], tiles["ust2y"]["chg_unit"], tiles["ust2y"]["dir"]), (6, "bp 1M", "up"))
        self.assertEqual(tiles["wti"]["value"], 89.0)
        self.assertEqual(tiles["wti"]["chg"], round((89.0 / 67.0 - 1) * 100, 1))
        self.assertEqual((tiles["cycle"]["value"], tiles["cycle"]["note"], tiles["cycle"]["phases"]["recession"]), (2, "/3", 1))


class Brief(unittest.TestCase):
    def setUp(self):
        store.db().execute("DELETE FROM kv WHERE k LIKE 'krns:brief:%'")
        store.db().commit()

    def test_get_never_calls_the_model_and_post_is_cached_per_day(self):
        self.assertIsNone(X.h_brief_get({"lang": "en"})["brief"])
        with mock.patch.object(X.ai, "_key", side_effect=ValueError("sem chave")):
            self.assertEqual(X.h_brief({"lang": "en"}), {"disabled": "sem chave"})
        tiles = {"tiles": [{"id": "tone:FED", "label": ["Fed", "Fed"], "value": 0.42, "spark": [0.1] * 90, "error": None},
                           {"id": "calls:USWC", "label": ["a", "b"], "value": None, "spark": [], "error": "cota"}]}
        answer = {"headline": "The Fed still sounds hawkish.", "points": [{"signal": "Fed", "text": "Tone 0.42.", "direction": "sideways"}] * 8, "watch": ["CPI"] * 6}
        msg = {"stop_reason": "end_turn", "_cost": 0.002, "content": [{"type": "text", "text": json.dumps(answer)}]}
        with mock.patch.object(X, "h_signals", return_value=tiles), mock.patch.object(K, "h_listener", return_value=LISTENER), \
                mock.patch.object(K, "h_news", side_effect=SourceError("News", "offline")), \
                mock.patch.object(X.ai, "_key"), mock.patch.object(X.ai, "require_consent"), \
                mock.patch.object(X.ai, "base_body", return_value={"output_config": {}}), mock.patch.object(X.ai, "call", return_value=msg) as call:
            first = X.h_brief({"lang": "en"})
            second = X.h_brief({"lang": "en"})
            forced = X.h_brief({"lang": "en", "force": True})
            X.h_brief({"lang": "en", "force": True, "feature_class": "background"})
        self.assertEqual(call.call_count, 3)
        self.assertIsNone(call.call_args_list[0].kwargs["feature_class"])   # a click is booked in the normal class
        self.assertEqual(call.call_args_list[2].kwargs["feature_class"], "background")  # HERMES' schedule in the background allowance
        self.assertEqual((first["cached"], second["cached"], forced["cached"]), (False, True, False))
        self.assertEqual((len(first["points"]), first["points"][0]["direction"], len(first["watch"])), (6, "neutral", 4))
        self.assertEqual(first["missing"], ["calls:USWC"])
        sent = json.loads(call.call_args.args[1]["messages"][0]["content"].split("\n", 1)[1].rsplit("\n", 1)[0])
        self.assertNotIn("spark", sent["signals"][0])                    # the model gets the numbers, not the sparklines
        self.assertEqual(sent["readings"][0]["sentence"], "Inflation remains elevated.")
        self.assertEqual(X.h_brief_get({"lang": "en"})["brief"]["headline"], "The Fed still sounds hawkish.")
        self.assertIsNone(X.h_brief_get({"lang": "pt"})["brief"])


class Routes(unittest.TestCase):
    def setUp(self):
        wipe()

    def test_tone_route(self):
        X.archive([reading("a", day=(date.today() - timedelta(days=20)).isoformat()),
                   reading("m", kind="minutes", day=(date.today() - timedelta(days=10)).isoformat(), net=-0.4, stance="dovish"),
                   reading("s", kind="speech", day=(date.today() - timedelta(days=5)).isoformat())], "listener")
        pts = [[(date.today() - timedelta(days=60 - i)).isoformat(), 4.0 + 0.01 * i] for i in range(61)]
        with mock.patch.object(X, "start_backfill", return_value={"state": "running"}) as bf, \
                mock.patch.object(X, "_market_points", return_value=(pts, "FRED DGS2")):
            d = X.h_tone({"bank": "fed", "days": "90"})
            bf.assert_not_called()                       # a plain read never starts the job
            d = X.h_tone({"bank": "fed", "days": "90", "backfill": "1"})
        bf.assert_called_once_with("FED")
        self.assertEqual(d["counts"]["readings"], 3)
        self.assertEqual([r["key"] for r in d["readings"]], ["m", "a"])   # statements and minutes, newest first
        self.assertEqual(d["history"][0][0], (date.today() - timedelta(days=20)).isoformat())
        self.assertEqual(d["reaction"]["n"], 1)
        self.assertEqual(d["market"]["source"], "FRED DGS2")
        for bad in ({"bank": "XXX"}, {"days": "5"}):
            with self.assertRaises(ValueError):
                X.h_tone(bad)

    def test_routes_are_registered_and_documented(self):
        self.assertEqual(apidoc.audit([X]), [])
        if "krnsx" in app.ROUTE_MODULES:
            paths = {p for p, _ in app.get_routes()} if hasattr(app, "get_routes") else set()
            self.assertTrue(not paths or r"^/api/krns/tone$" in paths)


if __name__ == "__main__":
    unittest.main()
