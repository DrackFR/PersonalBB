"""ALTD WP4 capture (altd_capture.py), offline: the pure cleaners (clean_stock, counter_flows), the capture universe,
capture passes with every source and the WP2 / WP5 modules mocked, the readers (store_counts, web_rank, app_series)
over rows written here, the All the Places backfill (run in a joined thread), the job state and the poller switch.
No test reaches the network: net._send fails the test."""

from _isolation import TMP as _TMP  # noqa: F401  (must stay the first import: pins temp state/data dirs)

import importlib.machinery  # noqa: E402
import importlib.util  # noqa: E402
import os  # noqa: E402
import sys  # noqa: E402
import threading  # noqa: E402
import types  # noqa: E402
import unittest  # noqa: E402
from datetime import date, datetime, timedelta, timezone  # noqa: E402
from unittest import mock  # noqa: E402

import personalbb_worker  # noqa: E402
from personalbb_worker import altd_capture as ac, config, net, store  # noqa: E402
from personalbb_worker.net import SourceError  # noqa: E402
from personalbb_worker.sources import alltheplaces, appstores, tranco  # noqa: E402

_RealThread = threading.Thread
_MISSING = object()

MAP = [{"sec": "WING.US", "domains": ["https://www.wingstop.com"],
        "apps": {"ios": ["454719277"], "android": ["com.wingstop.app"], "genre": "6023", "cc": ["us"]},
        "atp": [{"spider": "wingstop", "country": "US"}]}]


def _no_network(*a, **k):
    raise AssertionError("network call in an offline test")


def _rid(d: date) -> str:
    return f"{d.isoformat()}-13-32-15"


def _run(d: date, finished: bool = True) -> dict:
    rid = _rid(d)
    return {"run_id": rid, "start_time": f"{d.isoformat()}T13:32:15Z",
            "end_time": f"{(d + timedelta(days=4)).isoformat()}T20:00:00Z" if finished else None,
            "stats_url": f"https://alltheplaces-data.openaddresses.io/runs/{rid}/stats/_results.json", "spiders": 4321,
            "total_lines": 3000000}


def _install(test: unittest.TestCase, name: str, **attrs):
    """A stand-in personalbb_worker.<name> module (WP2 / WP5 modules may not exist yet), removed after the test."""
    full = f"personalbb_worker.{name}"
    mod = types.ModuleType(full)
    mod.__spec__ = importlib.machinery.ModuleSpec(full, None)
    mod.__dict__.update(attrs)
    old_mod, old_attr = sys.modules.get(full), getattr(personalbb_worker, name, _MISSING)
    sys.modules[full] = mod
    setattr(personalbb_worker, name, mod)

    def undo():
        if old_mod is None:
            sys.modules.pop(full, None)
        else:
            sys.modules[full] = old_mod
        if old_attr is _MISSING:
            if hasattr(personalbb_worker, name):
                delattr(personalbb_worker, name)
        else:
            setattr(personalbb_worker, name, old_attr)
    test.addCleanup(undo)
    return mod


def _without(test: unittest.TestCase, *names: str):
    """importlib.util.find_spec answers None for these modules (absent from the install)."""
    real = importlib.util.find_spec

    def fake(name, package=None):
        if name.rsplit(".", 1)[-1] in names:
            return None
        return real(name, package)
    p = mock.patch.object(importlib.util, "find_spec", side_effect=fake)
    p.start()
    test.addCleanup(p.stop)


class _Sync:
    def __init__(self, target, args):
        self.target, self.args = target, args

    def start(self):  # in a real thread (it closes its own store connection), joined at once
        t = _RealThread(target=self.target, args=self.args, daemon=True)
        t.start()
        t.join(60)


class _Base(unittest.TestCase):
    def setUp(self):
        for target, attr, value in ((net, "_send", mock.DEFAULT), (config, "MODE", "live")):
            p = mock.patch.object(target, attr, side_effect=_no_network) if value is mock.DEFAULT \
                else mock.patch.object(target, attr, value)
            p.start()
            self.addCleanup(p.stop)
        conn = ac._db()
        for t in ac.TABLES:
            conn.execute(f"DELETE FROM {t}")
        conn.execute("DELETE FROM kv WHERE k LIKE 'altdcap:%'")
        conn.commit()
        ac._state.update(poller=False, last_run=None, last_error=None, last_stats=None)
        ac._bf.update(running=False, spiders=set(), started_at=None, finished_at=None, error=None, requests=0,
                      runs_read=0)
        self.threads: list[str] = []

    def patch(self, target, attr, **kw):
        p = mock.patch.object(target, attr, **kw)
        m = p.start()
        self.addCleanup(p.stop)
        return m

    def sync_threads(self):
        def make(*a, **kw):
            name = kw.get("name") or ""
            if not name.startswith("altd-"):
                return _RealThread(*a, **kw)
            self.threads.append(name)
            return _Sync(kw.get("target"), kw.get("args", ()))
        self.patch(ac.threading, "Thread", side_effect=make)

    def rows(self, sql: str, params=()) -> list:
        return [tuple(r) for r in ac._db().execute(sql, params)]


# ------------------------------------------------------------------ pure cleaners

def _weekly(*vals, start="2026-01-03"):
    d0 = date.fromisoformat(start)
    return [[(d0 + timedelta(weeks=i)).isoformat(), v] for i, v in enumerate(vals)]


class CleanStockTest(unittest.TestCase):
    def vals(self, out):
        return [v for _, v in out["points"]]

    def test_flat_series_is_untouched(self):
        out = ac.clean_stock(_weekly(100, 101, 102))
        self.assertEqual((self.vals(out), out["flags"]), ([100, 101, 102], []))

    def test_spike_that_reverses_is_replaced(self):
        pts = _weekly(100, 100, 130, 101, 100)
        out = ac.clean_stock(pts)
        self.assertEqual(self.vals(out), [100, 100, 100, 101, 100])
        self.assertEqual(out["flags"], [{"date": pts[2][0], "type": "spike", "from": 100.0, "to": 130.0}])

    def test_move_that_holds_is_a_level_shift(self):
        pts = _weekly(100, 100, 60, 61, 60)
        out = ac.clean_stock(pts)
        self.assertEqual(self.vals(out), [100, 100, 60, 61, 60])
        self.assertEqual(out["flags"], [{"date": pts[2][0], "type": "level_shift", "from": 100.0, "to": 60.0}])

    def test_zeros_and_missing(self):
        out = ac.clean_stock(_weekly(100, 0, 101))
        self.assertEqual(self.vals(out), [100, 100, 101])
        self.assertEqual([f["type"] for f in out["flags"]], ["zero"])
        self.assertEqual(self.vals(ac.clean_stock(_weekly(0, 100))), [None, 100])  # never a 0
        self.assertEqual(self.vals(ac.clean_stock(_weekly(100, None, 101))), [100, None, 101])

    def test_newest_jump_is_pending(self):
        out = ac.clean_stock(_weekly(100, 100, 150))
        self.assertEqual(self.vals(out), [100, 100, 100])
        self.assertTrue(out["flags"][0]["pending"])

    def test_max_jump(self):
        self.assertEqual(ac.clean_stock(_weekly(100, 108, 100), max_jump=0.1)["flags"], [])
        self.assertEqual(len(ac.clean_stock(_weekly(100, 108, 100))["flags"]), 1)


class CounterFlowsTest(unittest.TestCase):
    def test_daily_diffs(self):
        out = ac.counter_flows([["2026-01-01", 1000], ["2026-01-02", 1100], ["2026-01-03", 1250]])
        self.assertEqual(out, {"points": [["2026-01-02", 100.0], ["2026-01-03", 150.0]], "flags": []})

    def test_gap_is_spread_over_the_days(self):
        out = ac.counter_flows([["2026-01-01", 1000], ["2026-01-04", 1300]])
        self.assertEqual(out["points"], [["2026-01-02", 100.0], ["2026-01-03", 100.0], ["2026-01-04", 100.0]])

    def test_reset_gives_missing_days(self):
        out = ac.counter_flows([["2026-01-01", 1000], ["2026-01-02", 900], ["2026-01-03", 950]])
        self.assertEqual(out["points"], [["2026-01-02", None], ["2026-01-03", 50.0]])
        self.assertEqual(out["flags"], [{"date": "2026-01-02", "type": "reset", "from": 1000.0, "to": 900.0}])

    def test_outlier_is_winsorized_to_the_trailing_median(self):
        caps = [[(date(2026, 1, 1) + timedelta(days=i)).isoformat(), 1000 + 100 * i] for i in range(11)]
        caps.append(["2026-01-12", caps[-1][1] + 5000])
        out = ac.counter_flows(caps)
        self.assertEqual(out["points"][-1], ["2026-01-12", 500.0])
        self.assertEqual(out["flags"], [{"date": "2026-01-12", "type": "winsorized", "from": 5000.0, "to": 500.0}])

    def test_unsorted_duplicates_and_missing(self):
        out = ac.counter_flows([["2026-01-03", 1300], ["2026-01-01", 1000], ["2026-01-02", None], ["2026-01-03", 1200]])
        self.assertEqual(out["points"], [["2026-01-02", 100.0], ["2026-01-03", 100.0]])
        self.assertEqual(ac.counter_flows([["2026-01-01", 5]]), {"points": [], "flags": []})


class UniverseTest(unittest.TestCase):
    def test_mappings_to_capture_lists(self):
        maps = [
            {"sec": "WING.US", "domains": ["https://www.wingstop.com"],
             "apps": {"ios": ["id454719277"], "android": ["com.wingstop.app"], "genre": "6023", "cc": ["us"]},
             "atp": [{"spider": "wingstop", "country": "US"}],
             "brands": [{"id": "uk", "domains": ["wingstop.co.uk"], "apps": {"ios": ["123"], "cc": ["gb", "bad!"]},
                         "atp": ["wingstop_gb"]}]},
            {"sec": "SBUX.US", "domains": ["starbucks.com", "not a domain"],
             "apps": {"ios": ["331177714"], "android": ["com.starbucks.mobilecard", "bad"], "cc": ["us", "br"]},
             "atp": [{"spider": "starbucks_us"}, {"spider": "bad spider"}]},
            "junk"]
        u = ac.universe(maps)
        self.assertEqual(u["secs"], ["WING.US", "SBUX.US"])
        self.assertEqual(u["domains"], ["wingstop.com", "wingstop.co.uk", "starbucks.com"])
        self.assertEqual(u["ios"], {"us": ["454719277", "331177714"], "gb": ["123"], "br": ["331177714"]})
        self.assertEqual(u["genres"], {"us": ["6023"]})
        self.assertEqual(u["android"], {"com.wingstop.app": "us", "com.starbucks.mobilecard": "us"})
        self.assertEqual(u["spiders"], ["wingstop", "wingstop_gb", "starbucks_us"])
        self.assertEqual(ac.universe([]), {"secs": [], "domains": [], "ios": {}, "genres": {}, "android": {},
                                           "spiders": []})


class StorefrontTest(_Base):
    """Apps saved without "cc" (the editor's blank template sends "cc": [], dropped on save) are captured in the
    storefront altd._apps_spec reads them from: br for a B3 entity, us otherwise, its brands included."""

    def setUp(self):
        super().setUp()
        from personalbb_worker import altd, altd_entities  # the reader side (WP5)
        self.altd, self.ents = altd, altd_entities
        self.addCleanup(altd.clear_cache)
        for sec in ("RADL3", "ZZZZ.US"):
            self.addCleanup(altd_entities.set_override, sec, None)

    def spec(self, sec: str, brand_id: str | None = None) -> dict:
        ctx = self.altd._Ctx(sec)
        return self.altd._apps_spec(ctx, self.altd._parts(ctx, "apps.ios", brand_id))

    def test_capture_and_reader_use_one_storefront(self):
        self.ents.set_override("RADL3", {"name": "Raia Drogasil", "brands": [
            {"id": "drogasil", "label": "Drogasil", "apps": {"ios": ["1111111111"]}}],
            "apps": {"ios": ["1186416040"], "android": ["com.raiadrogasil.app"], "cc": []}})
        self.ents.set_override("ZZZZ.US", {"name": "Zed", "apps": {"ios": ["2222222222"], "cc": []}})
        u = ac.universe([m for m in self.ents.all_mappings() if m["sec"] in ("RADL3", "ZZZZ.US")])
        self.assertEqual(u["ios"], {"br": ["1186416040", "1111111111"], "us": ["2222222222"]})
        self.assertEqual(u["android"], {"com.raiadrogasil.app": "br"})  # Play's gl: the first storefront
        for sec, brand_id in (("RADL3", None), ("RADL3", "drogasil"), ("ZZZZ.US", None)):
            spec = self.spec(sec, brand_id)
            captured_in = sorted(cc for cc, ids in u["ios"].items() if set(spec["ios"]) & set(ids))
            self.assertEqual(captured_in, spec["cc"], (sec, brand_id))
        # two daily captures (the counter grows 300 a day), read back as altd reads them
        day = {"n": 0}
        self.patch(appstores, "ios_lookup", side_effect=lambda ids, cc, force=False: {
            "apps": {i: {"ratings": 50000 + 300 * day["n"], "rating": 4.8, "version": "1", "name": "Drogasil",
                         "genre_id": "6020"} for i in ids}, "missing": [], "stale": False})
        self.patch(appstores, "chart_snapshot", return_value={"rows": [{"rank": 3, "id": "1186416040"}],
                                                               "stale": False})
        self.patch(appstores, "play_details", return_value={"real_installs": 1000000, "stale": False})
        for n in (1, 2):
            day["n"] = n
            with mock.patch.object(ac, "_utcnow", return_value=datetime(2026, 12, n, 10, 0, tzinfo=timezone.utc)):
                ac._capture_apps(u)
        out = ac.app_series(self.spec("RADL3"))
        self.assertEqual(out["ios_ratings"]["points"], [["2026-12-02", 300.0]])
        self.assertEqual(out["ios_rank"]["points"], [["2026-12-01", 3], ["2026-12-02", 3]])
        self.assertEqual(self.rows("SELECT DISTINCT cc FROM altd_app_stat WHERE store='android'"), [("br",)])

    def test_brands_with_and_without_cc_are_read_where_they_were_captured(self):
        # one brand names its storefront, the other does not: each is captured in its own (us, and the B3 home br),
        # and the entity-level read covers both, part by part
        self.ents.set_override("RADL3", {"name": "Raia Drogasil", "brands": [
            {"id": "raia", "label": "Raia", "apps": {"ios": ["3333333333"], "cc": ["us"]}},
            {"id": "drogasil", "label": "Drogasil", "apps": {"ios": ["1111111111"]}}]})
        u = ac.universe([m for m in self.ents.all_mappings() if m["sec"] == "RADL3"])
        self.assertEqual(u["ios"], {"us": ["3333333333"], "br": ["1111111111"]})
        for brand_id in (None, "raia", "drogasil"):
            spec = self.spec("RADL3", brand_id)
            captured_in = sorted(cc for cc, ids in u["ios"].items() if set(spec["ios"]) & set(ids))
            self.assertEqual(captured_in, sorted(spec["cc"]), brand_id)
            self.assertEqual(sorted(spec["pairs"]), sorted([i, cc] for cc, ids in u["ios"].items() for i in ids
                                                           if i in spec["ios"]), brand_id)

    def test_entity_reads_each_brand_in_its_own_storefront(self):
        # two brands captured daily in us, then brand b moved to gb (a correction) and captured there: b's old us rows
        # stop on day 10. The entity line reads each brand's own [app, storefront] (never a's app in gb or b's in
        # us), so it still sums a (us) and b (gb) instead of finding no day all four combinations have a value
        a, b = "1111111111", "2222222222"
        per_day, day = {a: 1000, b: 500}, {"n": 0}
        self.patch(appstores, "ios_lookup", side_effect=lambda ids, cc, force=False: {
            "apps": {i: {"ratings": 100000 + per_day[i] * day["n"], "rating": 4.5, "version": "1", "name": i,
                         "genre_id": "6023"} for i in ids}, "missing": [], "stale": False})
        self.patch(appstores, "chart_snapshot", return_value={"rows": [{"rank": 1, "id": a}], "stale": False})

        def brands(cc_b: str) -> dict:
            return {"name": "Zed", "brands": [{"id": "a", "label": "A", "apps": {"ios": [a], "cc": ["us"]}},
                                              {"id": "b", "label": "B", "apps": {"ios": [b], "cc": [cc_b]}}]}

        def capture(days) -> None:
            u = ac.universe([m for m in self.ents.all_mappings() if m["sec"] == "ZZZZ.US"])
            for n in days:
                day["n"] = n
                with mock.patch.object(ac, "_utcnow", return_value=datetime(2026, 11, n, 10, 0, tzinfo=timezone.utc)):
                    ac._capture_apps(u)

        self.ents.set_override("ZZZZ.US", brands("us"))
        capture(range(1, 11))
        self.ents.set_override("ZZZZ.US", brands("gb"))
        capture(range(11, 21))
        self.assertEqual(self.rows("SELECT app_id, cc, MIN(date), MAX(date) FROM altd_app_stat GROUP BY app_id, cc "
                                   "ORDER BY app_id, cc"),
                         [(a, "us", "2026-11-01", "2026-11-20"), (b, "gb", "2026-11-11", "2026-11-20"),
                          (b, "us", "2026-11-01", "2026-11-10")])
        self.altd.clear_cache()
        ctx = self.altd._Ctx("ZZZZ.US")
        self.assertEqual(ctx.series("ios_ratings")["points"], [[f"2026-11-{n:02d}", 1500.0] for n in range(12, 21)])
        self.assertEqual(ctx.series("ios_ratings", "b")["points"], [[f"2026-11-{n:02d}", 500.0] for n in range(12, 21)])
        self.assertEqual(len(ctx.series("ios_ratings", "a")["points"]), 19)
        spec = self.spec("ZZZZ.US")
        self.assertEqual((spec["cc"], spec["pairs"]), (["us", "gb"], [[a, "us"], [b, "gb"]]))
        self.assertEqual(ac.app_series(spec)["ios_ratings"]["components"], [f"{a}:us", f"{b}:gb"])


# ------------------------------------------------------------------ capture passes

class CaptureTest(_Base):
    def setUp(self):
        super().setUp()
        today = date.today()
        self.runs = [_run(today - timedelta(days=16)), _run(today - timedelta(days=9)), _run(today - timedelta(days=2), False)]
        self.patch(ac, "_mappings", return_value=MAP)
        self.ranks = self.patch(tranco, "ranks", return_value={"points": [["2026-12-01", 1500], ["2026-12-02", 1490]],
                                                                "stale": False})
        self.lookup = self.patch(appstores, "ios_lookup", return_value={
            "apps": {"454719277": {"ratings": 100000, "rating": 4.8, "version": "5.0", "name": "Wingstop",
                                   "genre_id": "6023"}}, "missing": [], "stale": False})
        self.charts = self.patch(appstores, "chart_snapshot", return_value={
            "rows": [{"rank": 1, "id": "1"}, {"rank": 2, "id": "454719277"}], "stale": False})
        self.play = self.patch(appstores, "play_details", return_value={
            "real_installs": 5000000, "min_installs": 1000000, "ratings": 20000, "score": 4.5, "reviews": None,
            "version": "1.0", "title": "Wingstop", "genre": "Food & Drink", "stale": False})
        self.history = self.patch(alltheplaces, "runs", return_value=self.runs)
        self.latest = self.patch(alltheplaces, "latest_run", return_value={**self.runs[-1], "stale": False})
        self.stats = self.patch(alltheplaces, "spider_stats", side_effect=lambda rid, s: {
            "count": 2736, "countries": {"US": 2001}, "errors": 0, "finish_reason": "finished",
            "finish_time": f"{rid[:10]}T20:00:00+00:00"})
        self.consensus = _install(self, "altd_truth", capture_consensus=mock.MagicMock(
            return_value={"captured": 1, "failed": {}})).capture_consensus

    def test_full_pass_then_nothing_twice(self):
        out = ac.capture_once("all")
        self.assertTrue(out["ok"], out)
        self.assertEqual(set(out["kinds"]), set(ac.KINDS))
        self.assertEqual(out["universe"], {"secs": 1, "domains": 1, "ios": 1, "android": 1, "spiders": 1})
        self.lookup.assert_called_once_with(["454719277"], "us", force=True)
        self.assertEqual(self.charts.call_count, 4)
        self.assertEqual({c.args[:3] for c in self.charts.call_args_list},
                         {("us", "topfree", None), ("us", "topfree", "6023"), ("us", "topgrossing", None),
                          ("us", "topgrossing", "6023")})
        self.play.assert_called_once_with("com.wingstop.app", "us", force=True)
        self.ranks.assert_called_once_with("wingstop.com", force=True)
        self.consensus.assert_called_once_with(["WING.US"])
        today = ac._today()
        self.assertEqual(self.rows("SELECT store, app_id, ratings, installs, genre FROM altd_app_stat ORDER BY store"),
                         [("android", "com.wingstop.app", 20000, 5000000, "Food & Drink"),
                          ("ios", "454719277", 100000, None, "6023")])
        self.assertEqual(self.rows("SELECT COUNT(*), MIN(date) FROM altd_app_rank"), [(8, today)])
        self.assertEqual(self.rows("SELECT date, rank FROM altd_web_rank ORDER BY date"),
                         [("2026-12-01", 1500), ("2026-12-02", 1490)])
        # stores: the running run is skipped; the two finished ones are caught up, newest first
        self.assertEqual([c.args[0] for c in self.stats.call_args_list], [self.runs[1]["run_id"], self.runs[0]["run_id"]])
        self.assertEqual(self.rows("SELECT country, count FROM altd_store_count WHERE run_id=? ORDER BY country",
                                   (self.runs[1]["run_id"],)), [("", 2736), ("US", 2001)])
        self.assertEqual(self.rows("SELECT COUNT(*) FROM altd_atp_run"), [(3,)])
        for k in ac.KINDS:
            self.assertFalse(ac._due(k), k)
        again = ac.capture_once("all")
        self.assertTrue(again["ok"], again)
        self.assertEqual((self.lookup.call_count, self.charts.call_count, self.play.call_count, self.ranks.call_count,
                          self.stats.call_count), (1, 4, 1, 1, 2))
        self.assertEqual(again["kinds"]["apps"]["skipped"], 6)
        st = ac.status()
        self.assertEqual(st["rows"], {"altd_app_rank": 8, "altd_app_stat": 2, "altd_web_rank": 2, "altd_store_count": 4,
                                      "altd_atp_run": 3})
        self.assertEqual(st["kinds"]["web"]["date"], today)
        self.assertFalse(st["running"])
        self.assertIsNotNone(st["atp_history_at"])
        # the readers see what was captured
        sc = ac.store_counts([{"spider": "wingstop", "country": "US"}])
        self.assertEqual([v for _, v in sc["points"]], [2001.0, 2001.0])
        self.assertEqual(sc["backfill"], {"state": "done", "done": 2, "total": 2, "estimated": False})
        self.assertEqual(ac.web_rank(["wingstop.com"])["points"], [["2026-12-01", 1500], ["2026-12-02", 1490]])
        apps = ac.app_series(MAP[0]["apps"])
        self.assertEqual((apps["ios_rank"]["points"], apps["since"]), ([[today, 2]], today))
        self.assertEqual(apps["ios_ratings"]["points"], [])  # one capture: no flow yet

    def test_stale_copies_are_not_stored_as_today(self):
        self.ranks.return_value = {"points": [["2026-11-01", 9]], "stale": True}
        out = ac.capture_once("web")
        self.assertFalse(out["ok"])
        self.assertIn("stale", out["kinds"]["web"]["failed"]["wingstop.com"])
        self.assertEqual(self.rows("SELECT COUNT(*) FROM altd_web_rank"), [(0,)])
        self.assertTrue(ac._due("web"))

    def test_provider_failures_are_recorded(self):
        self.history.side_effect = SourceError(alltheplaces.SOURCE, "HTTP 503", 503)
        self.latest.side_effect = SourceError(alltheplaces.SOURCE, "HTTP 503", 503)
        self.ranks.side_effect = RuntimeError("boom")
        with mock.patch.object(ac.traceback, "print_exc"):
            out = ac.capture_once("all")
        self.assertFalse(out["ok"])
        self.assertIn("HTTP 503", out["kinds"]["stores"]["error"])
        self.assertIn("boom", out["kinds"]["web"]["error"])
        self.assertTrue(out["kinds"]["apps"]["captured"] > 0)  # one failing kind does not stop the others
        self.assertIn("stores:", ac.status()["last_error"])
        self.assertTrue(ac._due("stores"))
        self.assertFalse(ac._due("apps"))

    def test_tries_per_day(self):
        for _ in range(ac.MAX_TRIES_DAY):
            self.assertTrue(ac._due("web"))
            ac._mark("web", {"error": "x"})
        self.assertFalse(ac._due("web"))

    def test_app_counters_wait_for_their_hour(self):
        base = datetime(2026, 12, 3, 5, 0, tzinfo=timezone.utc)
        ac._save_state({"kinds": {"apps": {"date": "2026-12-02"}}})
        self.assertFalse(ac._due("apps", base))
        self.assertTrue(ac._due("apps", base.replace(hour=ac.APP_HOUR_UTC)))
        ac._save_state({"kinds": {"apps": {"date": "2026-11-29"}}})
        self.assertTrue(ac._due("apps", base))  # catch-up after a gap
        self.assertTrue(ac._due("web", base))

    def test_what_and_fixtures(self):
        with self.assertRaises(ValueError):
            ac.capture_once("everything")
        with mock.patch.object(config, "MODE", "fixtures"):
            out = ac.capture_once()
        self.assertTrue(out["fixture"])
        for m in (self.ranks, self.lookup, self.charts, self.play, self.history, self.latest, self.consensus):
            m.assert_not_called()

    def test_busy_and_background(self):
        with ac._run_lock:
            self.assertTrue(ac.capture_once("web")["busy"])
            self.assertTrue(ac.capture_once("web", wait=False)["busy"])
        self.sync_threads()
        out = ac.capture_once("web", wait=False)
        self.assertEqual((out["ok"], out["started"], self.threads), (True, True, ["altd-capture-now"]))
        self.assertEqual(self.rows("SELECT COUNT(*) FROM altd_web_rank"), [(2,)])
        self.assertEqual(ac.status()["last_stats"]["kinds"]["web"]["captured"], 1)


class UniverseSourceTest(_Base):
    def test_entities_module_missing(self):
        _without(self, "altd_entities")
        out = ac.capture_once("web")
        self.assertFalse(out["ok"])
        self.assertIn("altd_entities", out["error"])
        self.assertIn("altd_entities", ac.status()["last_error"])

    def test_entities_module_present(self):
        _install(self, "altd_entities", all_mappings=lambda: MAP + ["junk"])
        self.assertEqual(ac._mappings(), MAP)
        _install(self, "altd_entities")
        with self.assertRaises(LookupError):
            ac._mappings()

    def test_consensus_optional(self):
        u = ac.universe(MAP)
        _without(self, "altd_truth")
        self.assertIn("altd_truth", ac._capture_consensus(u)["skipped"])
        self.assertTrue(ac._ok(ac._capture_consensus(u)))

    def test_consensus_without_securities(self):
        fn = _install(self, "altd_truth", capture_consensus=mock.MagicMock()).capture_consensus
        self.assertIn("skipped", ac._capture_consensus(ac.universe([])))
        fn.assert_not_called()

    def test_consensus_ok_false_is_retried(self):
        """altd_truth's answer lists every security in "captured" even when nothing was stored: its "ok" decides."""
        _install(self, "altd_entities", all_mappings=lambda: MAP)
        failed = {"ok": False, "date": "2026-12-03", "captured": [{"sec": "WING.US", "yahoo": 0, "tradingview": 0,
                                                                   "history": 0}],
                  "errors": [{"sec": "WING.US", "source": "yahoo", "error": "HTTP 503"}], "fixture": False, "notes": []}
        fn = _install(self, "altd_truth", capture_consensus=mock.MagicMock(return_value=failed)).capture_consensus
        out = ac.capture_once("consensus")
        self.assertFalse(out["ok"])
        self.assertTrue(ac._due("consensus"))
        self.assertEqual(out["kinds"]["consensus"]["errors"][0]["source"], "yahoo")
        fn.return_value = {**failed, "ok": True}
        self.assertTrue(ac.capture_once("consensus")["ok"])
        self.assertFalse(ac._due("consensus"))
        self.assertEqual(fn.call_count, 2)


# ------------------------------------------------------------------ poller

class _Stop(BaseException):
    pass


class PollerTest(_Base):
    def test_off_under_the_test_profile(self):
        thread = self.patch(ac.threading, "Thread")
        self.assertIn("PERSONALBB_TEST_ALTD_CAPTURE", ac.auto_off())
        ac.start_poller()
        thread.assert_not_called()
        self.assertFalse(ac.status()["poller"])
        with mock.patch.object(config, "MODE", "fixtures"):
            self.assertIn("fixtures", ac.auto_off())

    def test_on_when_asked_and_errors_stay_in_the_thread(self):
        thread = self.patch(ac.threading, "Thread")
        with mock.patch.dict(os.environ, {"PERSONALBB_TEST_ALTD_CAPTURE": "1"}):
            self.assertIsNone(ac.auto_off())
            ac.start_poller()
            ac.start_poller()  # idempotent
        thread.assert_called_once()
        self.assertEqual((thread.call_args.kwargs["name"], thread.call_args.kwargs["daemon"]), ("altd-capture", True))
        loop = thread.call_args.kwargs["target"]
        self.patch(ac, "_sleep", side_effect=[None, _Stop()])
        self.patch(ac, "_poll_once", side_effect=RuntimeError("boom"))
        self.patch(ac.traceback, "print_exc")
        with self.assertRaises(_Stop):
            loop()
        self.assertIn("boom", ac.status()["last_error"])

    def test_poll_once_runs_only_due_kinds(self):
        self.patch(ac, "_due", side_effect=lambda k: k == "web")
        p = self.patch(ac, "_pass", return_value={"ok": True})
        ac._poll_once()
        p.assert_called_once_with(["web"])
        self.patch(ac, "_due", return_value=False)
        self.assertIsNone(ac._poll_once())


# ------------------------------------------------------------------ readers over stored rows

def _store_rows(rows):
    """rows: (run_id, spider, country, count, errors, finish_reason, finish_time, origin)."""
    conn = ac._db()
    conn.executemany("INSERT INTO altd_store_count(run_id, spider, country, count, errors, finish_reason, finish_time, "
                     "origin, ingested_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'x')", rows)
    conn.commit()


class StoreCountsTest(_Base):
    def setUp(self):
        super().setUp()
        self.ids = [_rid(date(2024, 3, 2)), _rid(date(2024, 3, 9)), _rid(date(2025, 3, 22)), _rid(date(2025, 3, 29)),
                    _rid(date(2025, 4, 5)), _rid(date(2025, 4, 12)), _rid(date(2025, 4, 19))]
        ac._upsert_runs([_run(date.fromisoformat(r[:10])) for r in self.ids])
        a, b, c, d, e, f, g = self.ids
        _store_rows([
            (a, "wingstop", "", 2500, 0, None, None, "results"),
            (b, "wingstop", "", 2510, 0, None, None, "results"),
            (c, "wingstop", "", 2700, 0, "finished", "2025-03-24T10:00:00", "stats"),
            (c, "wingstop", "US", 2001, 0, "finished", "2025-03-24T10:00:00", "stats"),
            (d, "wingstop", "", 2705, 400, "finished", "2025-03-31T10:00:00", "stats"),
            (d, "wingstop", "US", 2005, 400, "finished", "2025-03-31T10:00:00", "stats"),
            (e, "wingstop", "", 3300, 0, "finished", "2025-04-07T10:00:00", "stats"),
            (e, "wingstop", "US", 2600, 0, "finished", "2025-04-07T10:00:00", "stats"),
            (f, "wingstop", "", 2710, 3, "finished", "2025-04-14T10:00:00", "stats"),
            (f, "wingstop", "US", 2010, 3, "finished", "2025-04-14T10:00:00", "stats"),
            (g, "wingstop", "", None, None, None, None, "absent")])

    def test_one_spider_in_one_country(self):
        out = ac.store_counts([{"spider": "wingstop", "country": "us"}])
        # before the split: the total x the US share (median of the valid split runs: 2001/2700, 2600/3300, 2010/2710)
        self.assertEqual(out["points"], [["2024-03-06", 1854.2], ["2024-03-13", 1861.7], ["2025-03-24", 2001.0],
                                         ["2025-03-31", 2001.0], ["2025-04-07", 2001.0], ["2025-04-14", 2010.0]])
        self.assertEqual([f["type"] for f in out["flags"]], ["no_country_split", "level_shift", "stale", "spike"])
        split = out["flags"][0]
        self.assertEqual((split["share"], split["share_runs"], split["first"], split["through"], split["country"]),
                         (0.7417, 3, "2024-03-06", "2024-03-13", "US"))
        stale = out["flags"][2]
        self.assertEqual((stale["reason"], stale["carried"], stale["spider"]), ("errors=400", 2001.0, "wingstop:US"))
        per = out["per_spider"]["wingstop:US"]
        self.assertEqual((per["first"], per["last"], per["latest"]["count"]), ("2024-03-06", "2025-04-14", 2010))
        self.assertEqual((out["freq"], out["kind"], out["since"], out["fixture"]), ("W", "stock", "2024-03-06", False))
        self.assertEqual(out["backfill"]["state"], "missing")  # the run history was never stored

    def test_country_before_the_split_is_on_the_country_scale(self):
        """costco_ca_gb_us mapped to the US: the runs before 2025-03-22 have only the CA+GB+US total (~760), the
        later ones the US count (~620, growing ~2 % a year). Spliced as they were, the series stepped down at the split
        and the y/y against a pre-split base came out near -18 %."""
        runs, rows = [], []
        d = date(2024, 1, 6)
        while d <= date(2026, 3, 28):
            rid, w = _rid(d), (d - date(2024, 1, 6)).days / 7
            runs.append(_run(d))
            us = round(612 + 0.12 * w)
            total = us + round(139 + 0.04 * w)
            if rid[:10] < alltheplaces.STATS_FROM:
                rows.append((rid, "costco_ca_gb_us", "", total, 0, None, None, "results"))
            else:
                ft = f"{(d + timedelta(days=2)).isoformat()}T10:00:00+00:00"
                rows += [(rid, "costco_ca_gb_us", "", total, 0, "finished", ft, "stats"),
                         (rid, "costco_ca_gb_us", "US", us, 0, "finished", ft, "stats")]
            d += timedelta(weeks=1)
        ac._upsert_runs(runs)
        _store_rows(rows + [(_rid(date(2024, 3, 2)), "old_chain", "", 300, 0, None, None, "results")])
        out = ac.store_counts([{"spider": "costco_ca_gb_us", "country": "US"}])
        pts = dict(out["points"])
        self.assertEqual([f["type"] for f in out["flags"]], ["no_country_split"])  # no step at the split
        split = out["flags"][0]
        self.assertEqual((split["share"], split["share_runs"], split["first"], split["through"]),
                         (0.8136, 4, "2024-01-10", "2025-03-19"))
        self.assertEqual((pts["2025-03-19"], pts["2025-03-24"]), (618.4, 620.0))  # 760 x 620/762, then the US count
        yoy = pts["2026-02-16"] / pts["2025-02-19"] - 1  # 52 weeks apart, the base before the split
        self.assertAlmostEqual(yoy, 0.01, delta=0.01)
        # no run with the split to measure the share: the totals stay as they are, flagged
        old = ac.store_counts([{"spider": "old_chain", "country": "US"}])
        self.assertEqual((old["points"], old["flags"][0]["share"]), ([["2024-03-06", 300.0]], None))

    def test_errors_are_weighed_against_the_spider_total(self):
        """log_count/ERROR is the spider's (copied onto every country row): 35 errors on 760 listings pass the 5 %
        rule for the spider total and must pass it for its US row (620) too."""
        ids = [_rid(date(2025, 11, 1)), _rid(date(2025, 11, 8)), _rid(date(2025, 11, 15))]
        rows = []
        for rid, us, err in zip(ids, (618, 620, 621), (0, 35, 0)):
            ft = f"{rid[:10]}T22:00:00+00:00"
            rows.append((rid, "costco_ca_gb_us", "", us + 140, err, "finished", ft, "stats"))
            rows += [(rid, "costco_ca_gb_us", cc, n, err, "finished", ft, "stats")
                     for cc, n in (("US", us), ("CA", 111), ("GB", 29))]
        _store_rows(rows)
        tot = ac.store_counts([{"spider": "costco_ca_gb_us"}])
        us = ac.store_counts([{"spider": "costco_ca_gb_us", "country": "US"}])
        self.assertEqual(([v for _, v in tot["points"]], tot["flags"]), ([758.0, 760.0, 761.0], []))
        self.assertEqual(([v for _, v in us["points"]], us["flags"]), ([618.0, 620.0, 621.0], []))
        _store_rows([(_rid(date(2025, 11, 22)), "costco_ca_gb_us", c, n, 40, "finished", "2025-11-22T22:00:00+00:00",
                      "stats") for c, n in (("", 762), ("US", 622))])  # 40 > 5 % of 762: invalid for both
        self.assertEqual([(f["type"], f["reason"]) for f in ac.store_counts([{"spider": "costco_ca_gb_us",
                                                                               "country": "US"}])["flags"]],
                         [("stale", "errors=40")])

    def test_spider_total_and_the_sum(self):
        _store_rows([(self.ids[4], "starbucks_us", "", 16000, 0, "finished", "2025-04-08T10:00:00", "stats"),
                     (self.ids[5], "starbucks_us", "", 16010, 0, "finished", "2025-04-16T10:00:00", "stats")])
        out = ac.store_counts([{"spider": "wingstop"}, {"spider": "starbucks_us"}, "wingstop"])
        self.assertEqual(set(out["per_spider"]), {"wingstop", "starbucks_us"})
        self.assertEqual(out["per_spider"]["wingstop"]["points"][-1], ["2025-04-14", 2710.0])
        pts = dict(out["points"])
        self.assertEqual(pts["2025-04-16"], 2710.0 + 16010.0)  # dated by the latest finish of the run
        self.assertEqual(pts["2025-03-24"], 2700.0)  # starbucks_us has no value yet: left out, flagged
        partial = [f for f in out["flags"] if f["type"] == "partial"]
        self.assertEqual((partial[0]["spider"], partial[0]["first"], partial[0]["last"]),
                         ("starbucks_us", "2024-03-06", "2025-03-31"))

    def test_inputs_and_fixtures(self):
        for bad in ([], [{"spider": "bad spider"}], [{"spider": "wingstop", "country": "USA"}]):
            with self.assertRaises(ValueError):
                ac.store_counts(bad)
        with mock.patch.object(config, "MODE", "fixtures"):
            a = ac.store_counts([{"spider": "wingstop", "country": "US"}])
            b = ac.store_counts([{"spider": "wingstop", "country": "US"}])
        self.assertTrue(a["fixture"])
        self.assertEqual(a["points"], b["points"])
        self.assertEqual((len(a["points"]), a["backfill"]["state"]), (260, "done"))


class BackfillTest(_Base):
    def setUp(self):
        super().setUp()
        today = date.today()
        self.list = [_run(date(2021, 6, 5)), _run(date(2024, 3, 2)), _run(date(2024, 3, 9)), _run(date(2025, 3, 22)),
                     _run(today - timedelta(days=9)), _run(today - timedelta(days=2), False)]
        self.ids = [r["run_id"] for r in self.list]
        self.patch(alltheplaces, "runs", return_value=self.list)
        self.patch(ac, "_mappings", return_value=MAP)  # capture universe: wingstop only

        def results(rid):
            if rid == self.ids[2]:
                raise LookupError("no stats")
            return {"run_id": rid, "spiders": {"wingstop": {"features": 2500, "errors": 0}}}
        self.results = self.patch(alltheplaces, "run_results", side_effect=results)
        self.fail_runs: set = set()

        def stats(rid, s):
            if rid in self.fail_runs:
                raise SourceError(alltheplaces.SOURCE, "HTTP 503", 503)
            if rid == self.ids[4]:
                raise LookupError("absent")
            return {"count": 2700, "countries": {"US": 2001}, "errors": 0, "finish_reason": "finished",
                    "finish_time": "2025-03-24T10:00:00"}
        self.stats = self.patch(alltheplaces, "spider_stats", side_effect=stats)
        self.sync_threads()

    def test_reads_the_history_once(self):
        latest_only = ac._backfill_state(["wingstop"])
        self.assertEqual((latest_only["state"], latest_only["estimated"]), ("missing", True))
        out = ac.ensure_store_backfill([{"spider": "wingstop", "country": "US"}])
        self.assertEqual(self.threads, ["altd-atp-backfill"])
        self.assertEqual(out, {"state": "done", "done": 4, "total": 4, "estimated": False, "fixture": False})
        self.assertEqual([c.args[0] for c in self.results.call_args_list], [self.ids[2], self.ids[1]])  # newest first
        self.assertEqual([c.args[0] for c in self.stats.call_args_list], [self.ids[4], self.ids[3]])
        self.assertEqual(self.rows("SELECT run_id, country, count, origin FROM altd_store_count ORDER BY run_id, country"),
                         [(self.ids[1], "", 2500, "results"), (self.ids[2], "", None, "absent"),
                          (self.ids[3], "", 2700, "stats"), (self.ids[3], "US", 2001, "stats"),
                          (self.ids[4], "", None, "absent")])
        st = ac.status()["backfill"]
        self.assertEqual((st["running"], st["error"], st["requests"], st["runs_read"], st["spiders"]),
                         (False, None, 4, 4, ["wingstop"]))
        self.assertEqual(st["progress"]["state"], "done")
        self.assertEqual(ac.ensure_store_backfill(["wingstop"])["state"], "done")
        self.assertEqual(self.threads, ["altd-atp-backfill"])  # nothing left: no second thread
        series = ac.store_counts([{"spider": "wingstop", "country": "US"}])
        self.assertEqual(series["backfill"]["state"], "done")
        self.assertEqual(len(series["points"]), 2)

    def test_resumes_where_it_failed(self):
        self.fail_runs = {self.ids[3]}
        out = ac.ensure_store_backfill(["wingstop"])
        self.assertEqual((out["state"], out["done"], out["total"]), ("missing", 3, 4))
        self.assertIsNone(ac.status()["backfill"]["error"])
        self.fail_runs = set()
        self.stats.reset_mock()
        self.results.reset_mock()
        self.assertEqual(ac.ensure_store_backfill(["wingstop"])["state"], "done")
        self.assertEqual([c.args for c in self.stats.call_args_list], [(self.ids[3], "wingstop")])
        self.results.assert_not_called()

    def test_old_runs_are_read_once_for_every_mapped_spider(self):
        """A _results.json (runs before 2025-03-22) lists every spider of its run: one download stores the whole
        capture universe, so the entities opened next only read their per-spider stats files."""
        self.patch(ac, "_mappings", return_value=MAP + [
            {"sec": "SBUX.US", "atp": [{"spider": "starbucks_us"}]},
            {"sec": "CMG.US", "atp": [{"spider": "chipotle", "country": "US"}]}])

        def results(rid):
            if rid == self.ids[2]:
                raise LookupError("no stats")
            return {"run_id": rid, "spiders": {"wingstop": {"features": 2500, "errors": 0},
                                               "starbucks_us": {"features": 16000, "errors": 1}}}
        self.results.side_effect = results
        self.assertEqual(ac.ensure_store_backfill(["wingstop"])["state"], "done")
        self.assertEqual([c.args[0] for c in self.results.call_args_list], [self.ids[2], self.ids[1]])
        self.assertEqual(self.rows("SELECT run_id, spider, count, origin FROM altd_store_count WHERE run_id < ? "
                                   "ORDER BY run_id, spider", (alltheplaces.STATS_FROM,)),
                         [(self.ids[1], "chipotle", None, "absent"), (self.ids[1], "starbucks_us", 16000, "results"),
                          (self.ids[1], "wingstop", 2500, "results"), (self.ids[2], "chipotle", None, "absent"),
                          (self.ids[2], "starbucks_us", None, "absent"), (self.ids[2], "wingstop", None, "absent")])
        self.stats.reset_mock()
        self.assertEqual(ac.ensure_store_backfill(["starbucks_us"])["state"], "done")
        self.assertEqual(ac.ensure_store_backfill([{"spider": "chipotle", "country": "US"}])["state"], "done")
        self.assertEqual(self.results.call_count, 2)  # the old runs were not downloaded again
        self.assertEqual([c.args for c in self.stats.call_args_list],
                         [(self.ids[4], "starbucks_us"), (self.ids[3], "starbucks_us"), (self.ids[4], "chipotle"),
                          (self.ids[3], "chipotle")])

    def test_history_failure_is_recorded(self):
        self.patch(alltheplaces, "runs", side_effect=SourceError(alltheplaces.SOURCE, "HTTP 503", 503))
        out = ac.ensure_store_backfill(["wingstop"])
        self.assertEqual(out["state"], "missing")
        self.assertIn("HTTP 503", ac.status()["backfill"]["error"])

    def test_fixtures(self):
        with mock.patch.object(config, "MODE", "fixtures"):
            out = ac.ensure_store_backfill(["wingstop"])
        self.assertEqual((out["state"], out["fixture"]), ("done", True))
        self.assertEqual(self.threads, [])
        with self.assertRaises(ValueError):
            ac.ensure_store_backfill([])


def _stat_rows(rows):
    """rows: (date, store, app_id, cc, ratings, installs, genre)."""
    conn = ac._db()
    conn.executemany("INSERT INTO altd_app_stat(date, store, app_id, cc, ratings, installs, genre, ingested_at) "
                     "VALUES (?, ?, ?, ?, ?, ?, ?, 'x')", rows)
    conn.commit()


class AppSeriesTest(_Base):
    def setUp(self):
        super().setUp()
        d0 = date(2026, 10, 1)
        self.days = [(d0 + timedelta(days=i)).isoformat() for i in range(21)]
        rows = []
        for i, d in enumerate(self.days):
            if i != 10:  # one missed capture: its flow is spread over two days
                rows.append((d, "ios", "454719277", "us", 100000 + 100 * i, None, "6023"))
            rows.append((d, "ios", "111", "us", 5000 + i, None, "6023"))  # an app that does not prompt for ratings
            rows.append((d, "android", "com.wingstop.app", "us", 20000, 5000000 + 3000 * i, "Food & Drink"))
        _stat_rows(rows)
        conn = ac._db()
        for i, d in enumerate(self.days):
            app = "454719277" if i % 2 == 0 else "999"
            conn.executemany("INSERT INTO altd_app_rank(date, store, cc, chart, genre, rank, app_id, ingested_at) "
                             "VALUES (?, 'ios', 'us', 'topfree', '6023', ?, ?, 'x')", [(d, 5, app), (d, 1, "1")])
        conn.commit()

    def test_flows_and_rank(self):
        out = ac.app_series({"ios": ["454719277", "111"], "android": ["com.wingstop.app"], "genre": "6023", "cc": ["US"]})
        r = out["ios_ratings"]
        self.assertEqual(r["points"], [[d, 100.0] for d in self.days[1:]])
        self.assertEqual(r["components"], ["454719277:us"])
        self.assertEqual([(f["type"], f["component"]) for f in r["flags"]], [("excluded", "111:us")])
        self.assertEqual(out["android_installs"]["points"], [[d, 3000.0] for d in self.days[1:]])
        rk = out["ios_rank"]
        self.assertEqual(rk["points"], [[d, 5 if i % 2 == 0 else None] for i, d in enumerate(self.days)])
        self.assertEqual((rk["chart"]["genre"], rk["chart"]["genre_label"]), ("6023", "Food & Drink"))
        self.assertEqual((out["since"], out["fixture"]), (self.days[0], False))

    def test_a_stopped_component_leaves_the_sum(self):
        # an app no longer captured after day 5 (delisted there): it leaves the sum, flagged, instead of ending the
        # whole line on its last day
        _stat_rows([(d, "ios", "222", "us", 200000 + 500 * i, None, "6023") for i, d in enumerate(self.days[:6])])
        r = ac.app_series({"ios": ["454719277", "222"], "cc": ["us"]})["ios_ratings"]
        self.assertEqual(r["points"], [[d, 100.0] for d in self.days[1:]])
        self.assertEqual(r["components"], ["454719277:us"])
        self.assertEqual([(f["type"], f["component"], f["last"]) for f in r["flags"]],
                         [("stopped", "222:us", self.days[5])])
        self.assertEqual(ac.app_series({"ios": ["222"]})["ios_ratings"]["points"],
                         [[d, 500.0] for d in self.days[1:6]])           # alone, nothing to compare it with

    def test_pairs_name_the_components(self):
        _stat_rows([(d, "ios", "454719277", "gb", 300 + 70 * i, None, "6023") for i, d in enumerate(self.days)])
        both = ac.app_series({"ios": ["454719277"], "cc": ["us", "gb"]})["ios_ratings"]  # without pairs: id x cc
        self.assertEqual(both["components"], ["454719277:us", "454719277:gb"])
        self.assertEqual(both["points"], [[d, 170.0] for d in self.days[1:]])
        one = ac.app_series({"ios": ["454719277"], "cc": ["us", "gb"], "pairs": [["id454719277", "GB"]]})
        self.assertEqual(one["ios_ratings"]["components"], ["454719277:gb"])
        self.assertEqual(one["ios_ratings"]["points"], [[d, 70.0] for d in self.days[1:]])
        for bad in ([["x", "us"]], [["454719277"]], "454719277:us", [["454719277", "usa"]]):
            with self.subTest(pairs=bad), self.assertRaises(ValueError):
                ac.app_series({"ios": ["454719277"], "pairs": bad})

    def test_genre_defaults_to_the_apps_own(self):
        out = ac.app_series({"ios": ["454719277"]})
        self.assertEqual(out["ios_rank"]["chart"]["genre"], "6023")
        self.assertEqual(out["ios_rank"]["points"][0], [self.days[0], 5])
        self.assertEqual(out["android_installs"]["points"], [])

    def test_inputs_and_fixtures(self):
        for bad in ("x", {}, {"ios": ["abc"]}, {"ios": ["1"], "cc": ["usa"]}):
            with self.assertRaises(ValueError):
                ac.app_series(bad)
        with mock.patch.object(config, "MODE", "fixtures"):
            a = ac.app_series({"ios": ["454719277"], "genre": "6023"})
            b = ac.app_series({"ios": ["454719277"], "genre": "6023"})
        self.assertTrue(a["fixture"])
        self.assertEqual(a["ios_ratings"]["points"], b["ios_ratings"]["points"])
        self.assertEqual((len(a["ios_ratings"]["points"]), a["android_installs"]["points"]), (400, []))


class WebRankTest(_Base):
    def test_reads_captured_ranks(self):
        conn = ac._db()
        conn.executemany("INSERT INTO altd_web_rank(domain, date, rank, ingested_at) VALUES (?, ?, ?, 'x')",
                         [("wingstop.com", "2026-11-02", 1510), ("wingstop.com", "2026-11-01", 1500),
                          ("chipotle.com", "2026-10-30", 800)])
        conn.commit()
        out = ac.web_rank(["https://www.wingstop.com", "chipotle.com", "WINGSTOP.com"])
        self.assertEqual((out["domain"], out["points"]), ("wingstop.com", [["2026-11-01", 1500], ["2026-11-02", 1510]]))
        self.assertEqual(set(out["per_domain"]), {"wingstop.com", "chipotle.com"})
        self.assertEqual((out["since"], out["kind"], out["fixture"]), ("2026-10-30", "rank", False))
        self.assertEqual(ac.web_rank(["unknown-example.com", "chipotle.com"])["domain"], "chipotle.com")
        self.assertEqual(ac.web_rank(["unknown-example.com"])["points"], [])
        for bad in ([], ["not a domain"]):
            with self.assertRaises(ValueError):
                ac.web_rank(bad)
        with mock.patch.object(config, "MODE", "fixtures"):
            fx = ac.web_rank(["wingstop.com"])
        self.assertEqual((fx["fixture"], len(fx["points"])), (True, 430))


class SchemaAndStatusTest(_Base):
    def test_tables_and_status(self):
        self.assertNotIn("{", ac.SCHEMA)
        names = {r[0] for r in ac._db().execute("SELECT name FROM sqlite_master WHERE name LIKE '%altd_%'")}
        self.assertTrue(set(ac.TABLES) | {"ix_altd_app_rank_app", "ix_altd_app_stat_app",
                                          "ix_altd_store_count_spider"} <= names)
        st = ac.status()
        self.assertEqual(set(st["rows"]), set(ac.TABLES))
        self.assertEqual((st["poller"], st["running"], st["fixture"]), (False, False, False))
        self.assertIn("PERSONALBB_TEST_ALTD_CAPTURE", st["auto_off"])
        self.assertIsInstance(st["gtrends"]["cookie"], bool)
        self.assertNotIn("progress", st["backfill"])
        self.assertIs(store.db(), ac._db())


if __name__ == "__main__":
    unittest.main()
