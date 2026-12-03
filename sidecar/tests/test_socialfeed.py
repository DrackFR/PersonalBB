"""NTRD social feed (socialfeed.py, sources/stocktwits.py, sources/apewisdom.py), offline: the parsers on the synthetic
fixtures (bodies and editorial summaries dropped), coverage spans, the poller's paging / budget / round-robin, retention,
coverage gaps that make a measure n/a (never zero), the public universe (never a user list) and the ADR mapping."""

import _isolation  # noqa: F401  (must stay the first import: temp state/data dirs before importing the worker)

import json
import sqlite3
import time
import unittest
from pathlib import Path
from unittest import mock

from personalbb_worker import config, newstrends, socialfeed as sf, store
from personalbb_worker.net import SourceError
from personalbb_worker.sources import apewisdom, stocktwits

FIXTURES = Path(__file__).resolve().parent / "fixtures" / "sources"
H = 3600.0


def _load(name: str) -> dict:
    return json.loads((FIXTURES / f"{name}.json").read_text("utf-8"))


# the adapters test_sources_inventory_fixtures.py uses for these two families (kept identical there)
def a_stocktwits(inp, st):
    if "trending" in inp:
        return {"trending": stocktwits.parse_trending(inp["trending"])}
    d = stocktwits.parse_stream(inp["payload"], inp.get("symbol"))
    return {"symbol": d["symbol"], "messages": d["messages"], "cursor": d["cursor"]}


def a_apewisdom(inp, st):
    d = apewisdom.parse_page(inp["payload"])
    return {"pages": d["pages"], "rows": d["rows"], "points": {r["ticker"]: r["mentions"] for r in d["rows"]}}


ADAPTERS = {"stocktwits": a_stocktwits, "apewisdom": a_apewisdom}


def _norm(x):
    return json.loads(json.dumps(x))


class FixtureCases(unittest.TestCase):
    def test_every_case(self):
        for fam, adapter in ADAPTERS.items():
            f = _load(fam)
            self.assertEqual(f["family"], fam)
            self.assertTrue(f["origin"].startswith("synthetic"))
            for name, case in f["cases"].items():
                with self.subTest(family=fam, case=name):
                    if "na" in case:
                        self.assertGreater(len(case["na"]), 20)
                        continue
                    if name == "revision":
                        a, b = _norm(adapter(case["first"], {}))["points"], _norm(adapter(case["second"], {}))["points"]
                        got = {"changed": {k: [a[k], b[k]] for k in a if k in b and a[k] != b[k]},
                               "added": sorted(k for k in b if k not in a), "dropped": sorted(k for k in a if k not in b)}
                        self.assertEqual(got, case["expect"])
                        continue
                    if "raises" in case:
                        with self.assertRaises(SourceError) as cm:
                            adapter(case["input"], {})
                        self.assertIn(case["match"], str(cm.exception))
                        continue
                    out = _norm(adapter(case["input"], {}))
                    for k, want in case["expect"].items():
                        self.assertEqual(out[k], want, k)

    def test_bodies_and_summaries_are_dropped_by_the_parser(self):
        f = _load("stocktwits")["cases"]
        d = stocktwits.parse_stream(f["success"]["input"]["payload"])
        text = json.dumps(d)
        self.assertNotIn("Synthetic message text", text)
        self.assertNotIn("synthetic_user", text)
        self.assertEqual({k for m in d["messages"] for k in m}, {"id", "symbol", "at", "label"})
        tr = stocktwits.parse_trending(f["success_trending"]["input"]["trending"])
        self.assertNotIn("Editorial summary", json.dumps(tr))

    def test_symbols(self):
        self.assertTrue(stocktwits.valid_symbol("BRK.B"))
        self.assertFalse(stocktwits.valid_symbol("BTC.X"))
        self.assertFalse(stocktwits.valid_symbol("PETR4.SA"))
        self.assertTrue(stocktwits.valid_symbol("PBR.A"))
        with self.assertRaises(ValueError):
            stocktwits.stream("bad symbol")


class Spans(unittest.TestCase):
    def test_merge_extend_and_cover(self):
        self.assertEqual(sf.merge_spans([[5, 9], [1, 3], [2, 4]]), [[1, 4], [5, 9]])
        self.assertEqual(sf.merge_spans([[1, 3], [5, 9]], cutoff=6), [[6, 9]])
        self.assertEqual(sf.extend_spans([[1, 5]], 4, 10, True), [[1, 10]])
        self.assertEqual(sf.extend_spans([[1, 5]], 8, 10, False), [[1, 5], [8, 10]])
        self.assertTrue(sf.covered([[0, 100]], 10, 90, 0))
        self.assertFalse(sf.covered([[20, 100]], 10, 90, 0))
        self.assertTrue(sf.covered([[0, 100]], 10, 120, 30))   # the round-robin slack after the span's end
        self.assertFalse(sf.covered([[0, 50], [60, 100]], 40, 70, 0))  # a gap inside the window


class Measures(unittest.TestCase):
    def test_sentiment_needs_five_labels(self):
        s = sf.social_sentiment([1, 1, -1, 0, 0, 0])
        self.assertIsNone(s["value"])
        self.assertEqual(s["status"], "few_labels")
        s = sf.social_sentiment([1, 1, 1, -1, 1, 0])
        self.assertAlmostEqual(s["value"], (4 - 1) / 5)
        self.assertEqual((s["bull"], s["bear"], s["n"], s["msgs"]), (4, 1, 5, 6))

    def test_gap_makes_velocity_na_not_zero(self):
        now = 1_800_000_000.0
        times = [now - 2 * H, now - H]
        st = sf.window_stats(times, [[now - 3 * H, now - 5 * H]], now, 8)
        self.assertEqual(st["status"], "not_covered")
        self.assertIsNone(st["recent"])
        self.assertIsNone(st["z"])
        # covered now, but only 3 earlier days: short history, recent counted, z null
        st = sf.window_stats(times, [[now - 3 * 86400 - 9 * H, now]], now, 8)
        self.assertEqual((st["status"], st["recent"], st["z"]), ("insufficient_history", 2, None))

    def test_velocity_with_history(self):
        now = 1_800_000_000.0
        times = sorted([now - d * 86400 - 2 * H for d in range(1, 29)] + [now - H * k for k in range(0, 8)])
        st = sf.window_stats(times, [[now - 30 * 86400, now]], now, 8)
        self.assertEqual(st["status"], "ok")
        self.assertEqual(st["recent"], 8)
        self.assertAlmostEqual(st["mean"], 1.0)
        self.assertAlmostEqual(st["ratio"], 9 / 2)
        self.assertGreater(st["z"], 2)

    def test_ape_velocity(self):
        self.assertAlmostEqual(sf.ape_velocity({"mentions": 150, "mentions_24h": 100}), 0.5)
        self.assertIsNone(sf.ape_velocity({"mentions": 150, "mentions_24h": 0}))
        self.assertIsNone(sf.ape_velocity(None))


def _page(ids, start_at, more=True):
    msgs = [{"id": i, "symbol": "TEST", "at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(start_at - (ids[0] - i) * 60)),
             "label": (1 if i % 3 == 0 else -1 if i % 3 == 1 else 0)} for i in ids]
    return {"symbol": "TEST", "messages": msgs, "cursor": {"more": more, "max": ids[-1] if ids else None}}


class Poller(unittest.TestCase):
    def setUp(self):
        sf._db()
        conn = store.db()
        for t in ("social_msg", "social_mention", "social_poll"):
            conn.execute(f"DELETE FROM {t}")
        conn.commit()

    def test_first_poll_then_joined_then_gap(self):
        now = time.time()
        calls = []

        def fetch(sym, max_id):
            calls.append(max_id)
            if max_id is None:
                return _page(list(range(130, 100, -1)), now - 60)
            return _page(list(range(max_id - 1, max_id - 31, -1)), now - 60 - (130 - max_id + 1) * 60)
        r = sf.poll_symbol("TEST", fetch, now)
        self.assertEqual((r["calls"], r["new"], r["joined"]), (sf.FIRST_PAGES, 60, False))
        st = sf.poll_state("TEST")
        self.assertEqual(st["last_id"], 130)
        self.assertEqual(len(st["spans"]), 1)
        self.assertLess(st["spans"][0][0], now - 50 * 60)
        # second poll: 5 new messages, then the page reaches id 130 → joined, the span grows
        later = now + 600
        r = sf.poll_symbol("TEST", lambda s, m: _page(list(range(135, 105, -1)), later - 30), later)
        self.assertTrue(r["joined"])
        self.assertEqual(r["new"], 5)
        st = sf.poll_state("TEST")
        self.assertEqual(len(st["spans"]), 1)
        self.assertEqual(st["spans"][0][1], later)
        # a busy burst: MAX_PAGES pages of new ids never reach 135 → a new span from the oldest message read
        much = later + 3600

        def busy(sym, max_id):
            top = 1000 if max_id is None else max_id - 1
            return _page(list(range(top, top - 30, -1)), much - (1000 - top) * 10)
        r = sf.poll_symbol("TEST", busy, much)
        self.assertEqual((r["calls"], r["joined"]), (sf.MAX_PAGES, False))
        st = sf.poll_state("TEST")
        self.assertEqual(len(st["spans"]), 2)
        self.assertFalse(sf.covered(st["spans"], later - 60, much, 0), "the gap between the polls is not covered")

    def test_failure_keeps_state_and_counts_the_call(self):
        def boom(sym, max_id):
            raise SourceError("StockTwits", "HTTP 429", 429)
        r = sf.poll_symbol("TEST", boom, time.time())
        self.assertEqual((r["calls"], r["new"]), (1, 0))
        self.assertIn("429", r["error"])
        self.assertEqual(sf.poll_state("TEST")["fails"], 1)

    def test_only_id_time_label_are_stored_and_retention(self):
        now = time.time()
        sf.save_messages("AAPL", [{"id": 1, "at": "2020-01-01T00:00:00Z", "label": 1, "body": "socialfeed-body-marker-7f3a"},
                                  {"id": 2, "at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(now - 60)), "label": -1, "body": "never"}])
        cols = [r[1] for r in store.db().execute("PRAGMA table_info(social_msg)")]
        self.assertEqual(cols, ["src", "id", "symbol", "at", "label"])
        sf.prune(now)
        left = store.rows("SELECT id FROM social_msg")
        self.assertEqual([r["id"] for r in left], [2])
        db = Path(config.STATE_DIR) / "personalbb.sqlite"
        if db.is_file():
            raw = db.read_bytes()
            self.assertNotIn(b"socialfeed-body-marker-7f3a", raw)

    def test_mentions_hourly_snapshot(self):
        now = time.time()
        sf.save_mentions([{"ticker": "NVDA", "mentions": 10, "mentions_24h": 5}], now)
        sf.save_mentions([{"ticker": "NVDA", "mentions": 12, "mentions_24h": 5}], now)
        self.assertEqual(store.one("SELECT COUNT(*) AS n FROM social_mention")["n"], 1)
        self.assertEqual(sf.latest_mentions()["NVDA"]["mentions"], 12)


class BudgetAndUniverse(unittest.TestCase):
    def test_round_robin_least_recent_first(self):
        u = ["AAPL", "NVDA", "TSLA"]
        self.assertEqual(sf.next_symbol(u, {}), "AAPL")
        self.assertEqual(sf.next_symbol(u, {"AAPL": 100.0, "NVDA": 50.0}), "TSLA")
        self.assertEqual(sf.next_symbol(u, {"AAPL": 100.0, "NVDA": 50.0, "TSLA": 70.0}), "NVDA")
        self.assertIsNone(sf.next_symbol([], {}))

    def test_error_pause_backs_off(self):
        sp = 24.0
        self.assertEqual(sf.error_pause(0, sp), sp)
        self.assertEqual(sf.error_pause(1, sp), 96)
        self.assertEqual(sf.error_pause(2, sp), 192)
        self.assertEqual(sf.error_pause(20, sp), 1800)  # a blocked source: once per half hour at most

    def test_budget_window(self):
        now = time.time()
        with mock.patch.object(sf, "_calls", __import__("collections").deque([now - 4000] + [now - 10] * 10)):
            self.assertEqual(sf.budget_left(now), sf.BUDGET_PER_HOUR - 10)

    def test_universe_is_public_lists_only(self):
        trending = [{"symbol": "INFQ", "kind": "Stock"}, {"symbol": "BTC.X", "kind": "Crypto"}]
        ape = [{"ticker": "NVDA"}, {"ticker": "SPY"}]
        news = ["ORCL.US", "PETR4", "WEGE3", "BRK-B.US"]
        u = sf.build_universe(trending, ape, news, {"PETR": [("PBR", "PETR3", 2), ("PBR-A", "PETR4", 2)]})
        self.assertEqual(u, ["INFQ", "NVDA", "SPY", "ORCL", "PBR", "BRK.B"])
        self.assertEqual(len(sf.build_universe([], [{"ticker": f"T{i}"} for i in range(100)], [], {}, cap=7)), 7)

    def test_kick_is_a_no_op_in_fixtures_mode(self):
        with mock.patch.object(config, "MODE", "fixtures"):
            self.assertFalse(sf.kick())
        self.assertFalse(sf._poller["on"])

    def test_adr_mapping_marks_via(self):
        self.assertEqual(newstrends.social_symbol("PETR4"), ("PBR.A", "PBR.A"))
        self.assertEqual(newstrends.social_symbol("PETR3"), ("PBR", "PBR"))
        self.assertEqual(newstrends.social_symbol("AAPL.US"), ("AAPL", None))
        self.assertEqual(newstrends.social_symbol("BRK-B.US"), ("BRK.B", None))
        self.assertEqual(newstrends.social_symbol("WEGE3"), (None, None))


class SocialRows(unittest.TestCase):
    def setUp(self):
        sf._db()
        conn = store.db()
        for t in ("social_msg", "social_mention", "social_poll"):
            conn.execute(f"DELETE FROM {t}")
        conn.commit()

    def test_listed_names_outside_the_universe_are_na_and_not_polled(self):
        now = time.time()
        sf._save_state("PBR.A", 10, now, [[now - 86400, now]], 0, None)
        sf.save_messages("PBR.A", [{"id": i, "at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(now - i * 600)), "label": 1}
                                   for i in range(1, 7)])
        with mock.patch.object(sf, "kick") as kick:
            rows, _ = newstrends.social_rows("ssent", 8, now, ["PETR4", "ZZZZ.US", "WEGE3"])
        kick.assert_not_called()
        by = {r["ticker"]: r for r in rows}
        self.assertEqual(by["PETR4"]["via"], "PBR.A")
        self.assertAlmostEqual(by["PETR4"]["value"], 1.0)
        self.assertEqual(by["ZZZZ.US"]["status"], "not_polled")
        self.assertIsNone(by["ZZZZ.US"]["value"])
        self.assertEqual(by["WEGE3"]["status"], "no_social")
        self.assertIsNone(by["WEGE3"]["value"])

    def test_uncovered_period_is_na(self):
        now = time.time()
        sf._save_state("AAPL", 10, now - 3 * 3600, [[now - 5 * 3600, now - 3 * 3600]], 0, None)
        rows, _ = newstrends.social_rows("svol", 8, now, None)
        self.assertEqual(rows[0]["status"], "not_covered")
        self.assertIsNone(rows[0]["value"])



def _reset_poller():
    sf._tried.clear()
    sf._missing.clear()
    sf._poller.update(forbidden=0, blocked_until=0.0, error=None)


class ReviewFixes(unittest.TestCase):
    """Round-robin past a failing symbol, 403 back-off, the archive gap, stale ApeWisdom copies, small ApeWisdom bases and
    the forum-mention fallback of social volume."""

    def setUp(self):
        sf._db()
        conn = store.db()
        for t in ("social_msg", "social_mention", "social_poll"):
            conn.execute(f"DELETE FROM {t}")
        conn.commit()
        _reset_poller()

    def tearDown(self):
        _reset_poller()

    def test_a_symbol_without_a_stream_does_not_stall_the_round_robin(self):
        now = time.time()
        u = ["AAA", "BBB", "CCC"]

        def missing(sym, max_id):
            raise LookupError(f"{sym}: no StockTwits stream for this symbol")
        sym = sf.choose(u, now)
        self.assertEqual(sym, "AAA")
        res = sf.poll_symbol(sym, missing, now)
        self.assertTrue(res["missing"])
        fails = sf.after_poll(sym, res, 0, now)
        self.assertEqual(fails, 0, "one symbol's 404 does not drive the global back-off")
        self.assertEqual(sf.choose(u, now + 1), "BBB")
        self.assertIsNone(sf.poll_state("AAA")["last_poll"], "last_poll (the span start) is untouched by a failure")
        # set aside for MISSING_SKIP even when it is the least recently polled again
        sf._tried.update(BBB=now + 2, CCC=now + 3)
        self.assertEqual(sf.choose(u, now + 4), "BBB")
        self.assertEqual(sf.choose(u, now + sf.MISSING_SKIP + 1), "AAA")

    def test_a_transient_error_moves_on_but_counts_for_the_source(self):
        now = time.time()

        def boom(sym, max_id):
            raise SourceError("StockTwits", "HTTP 500", 500)
        res = sf.poll_symbol("AAA", boom, now)
        self.assertEqual(sf.after_poll("AAA", res, 0, now), 1)
        self.assertEqual(sf.choose(["AAA", "BBB"], now + 1), "BBB")
        self.assertFalse(sf.blocked(now + 1))

    def test_repeated_403_stop_stocktwits_for_six_hours(self):
        now = time.time()

        def refused(sym, max_id):
            raise SourceError("StockTwits", "HTTP 403", 403)
        fails = 0
        for k, sym in enumerate(["AAA", "BBB", "CCC"]):
            self.assertFalse(sf.blocked(now + k))
            fails = sf.after_poll(sym, sf.poll_symbol(sym, refused, now + k), fails, now + k)
        self.assertEqual(fails, 3)
        self.assertTrue(sf.blocked(now + 10))
        self.assertTrue(sf.blocked(now + sf.FORBID_PAUSE - 60))
        self.assertFalse(sf.blocked(now + 2 + sf.FORBID_PAUSE + 1))
        self.assertIn("403", sf._poller["error"])
        with mock.patch.object(sf.time, "time", return_value=now + 10):
            self.assertIsNotNone(sf.status()["blocked_until"])
        # a success in between resets the 403 count
        _reset_poller()
        sf.after_poll("AAA", {"error": "StockTwits: HTTP 403", "http": 403}, 0, now)
        sf.after_poll("BBB", {"error": None}, 0, now)
        sf.after_poll("CCC", {"error": "StockTwits: HTTP 403", "http": 403}, 0, now)
        self.assertFalse(sf.blocked(now + 1))

    def test_window_counted_up_to_the_archive_end(self):
        now = 1_800_000_000.0
        # a steady 4 messages an hour for 30 days; the archive ends 30 min before now (the round-robin lag)
        times = [now - 30 * 86400 + k * 900 for k in range(30 * 96)]
        times = [t for t in times if t <= now - 1800]
        span = [[now - 30 * 86400, now - 1800]]
        for hours in (1, 4, 8):
            st = sf.window_stats(times, span, now, hours)
            self.assertEqual(st["status"], "ok", hours)
            self.assertAlmostEqual(st["gap"], 1800)
            self.assertAlmostEqual(st["ratio"], 1.0, places=6, msg=hours)
            self.assertAlmostEqual(st["z"], 0.0, places=6, msg=hours)
        self.assertEqual(sf.window_stats(times, span, now, 1)["recent"], 2)  # the 30 covered minutes
        # a span up to now: no gap
        self.assertEqual(sf.window_stats(times, [[now - 30 * 86400, now]], now, 8)["gap"], 0.0)

    def test_stale_apewisdom_copy_is_not_saved_as_this_hour(self):
        from personalbb_worker import kvcache, newspages
        rows = [{"ticker": "NVDA", "mentions": 50, "mentions_24h": 40}]
        with mock.patch.object(kvcache, "cached", return_value=([], "x", False)), \
                mock.patch.object(newspages, "stories", return_value=[]), \
                mock.patch.object(apewisdom, "top", return_value={"rows": rows, "ingested_at": "2026-11-30T00:00:00Z", "stale": True}), \
                mock.patch.object(sf, "save_mentions") as save:
            u = sf.universe(force=True)
        save.assert_not_called()
        self.assertIn("NVDA", u, "a stale list still feeds the universe")
        with mock.patch.object(kvcache, "cached", return_value=([], "x", False)), \
                mock.patch.object(newspages, "stories", return_value=[]), \
                mock.patch.object(apewisdom, "top", return_value={"rows": rows, "ingested_at": "2026-12-03T00:00:00Z", "stale": False}), \
                mock.patch.object(sf, "save_mentions") as save:
            sf.universe(force=True)
        save.assert_called_once_with(rows)

    def test_universe_skips_trending_while_blocked(self):
        from personalbb_worker import kvcache, newspages
        sf._poller["blocked_until"] = time.time() + 3600
        with mock.patch.object(kvcache, "cached") as cached, mock.patch.object(newspages, "stories", return_value=[]), \
                mock.patch.object(apewisdom, "top", return_value={"rows": [], "ingested_at": None, "stale": False}):
            sf.universe(force=True)
        cached.assert_not_called()

    def test_apewisdom_velocity_needs_a_base(self):
        r = sf.ape_velocity_row({"mentions": 84, "mentions_24h": 1})
        self.assertEqual((r["value"], r["status"]), (None, "small_base"))
        self.assertIn("small base", r["reason"]["en"])
        self.assertEqual(sf.ape_velocity_row({"mentions": 9, "mentions_24h": 5})["status"], "small_base")
        ok = sf.ape_velocity_row({"mentions": 30, "mentions_24h": 3})
        self.assertEqual(ok["status"], "ok")
        self.assertAlmostEqual(ok["value"], 9.0)
        self.assertEqual(sf.ape_velocity_row({"mentions": 30, "mentions_24h": 0})["status"], "no_data")

    def test_forum_volume_from_snapshots(self):
        now = 1_800_000_000.0
        one = sf.ape_volume([{"at": now - 1800, "mentions": 40, "mentions_24h": 25}], now, 1)
        self.assertEqual((one["value"], one["base"], one["days_found"]), (40, 25, 1))
        snaps = [{"at": now - k * 86400 - 600, "mentions": 10 + k, "mentions_24h": 100} for k in (0, 2, 4, 6)]
        wk = sf.ape_volume(snaps, now, 7)
        # days 0, 2, 4, 6 from their own snapshot; days 1, 3, 5 from the next day's "24 h ago" count
        self.assertEqual(wk["value"], 10 + 12 + 14 + 16 + 3 * 100)
        short = sf.ape_volume(snaps[:2], now, 7)
        self.assertIsNone(short["value"])
        self.assertEqual(short["days_found"], 4)


class SocialRowsReview(unittest.TestCase):
    def setUp(self):
        sf._db()
        conn = store.db()
        for t in ("social_msg", "social_mention", "social_poll"):
            conn.execute(f"DELETE FROM {t}")
        conn.commit()
        _reset_poller()

    def test_svol_falls_back_to_forum_mentions_without_stocktwits(self):
        now = time.time()
        sf.save_mentions([{"ticker": "NVDA", "mentions": 120, "mentions_24h": 80}, {"ticker": "BRK.B", "mentions": 15, "mentions_24h": 12}], now)
        rows, st = newstrends.social_rows("svol", 24, now, None)
        by = {r["ticker"]: r for r in rows}
        self.assertEqual(set(by), {"NVDA.US", "BRK-B.US"}, "feed ids use the dash form of class shares")
        self.assertEqual(by["BRK-B.US"]["code"], "BRK-B.US")
        n = by["NVDA.US"]
        self.assertEqual((n["value"], n["status"], n["extra"]["basis"]), (120, "ok", "apewisdom_mentions"))
        self.assertAlmostEqual(n["z"], (120 - 80) / 80 ** 0.5)
        self.assertEqual(st["forum_rows"], 2)
        # 1W without a week of snapshots: n/a with the reason, never a partial sum
        rows, st = newstrends.social_rows("svol", 168, now, None)
        self.assertTrue(all(r["value"] is None and r["status"] == "forum_short" for r in rows))
        # shorter periods never use the forum counts (a 24 h count is not an hour's volume)
        rows, _ = newstrends.social_rows("svol", 8, now, None)
        self.assertEqual(rows, [])
        # social sentiment stays n/a: a listed name with forum counts only is not polled
        rows, _ = newstrends.social_rows("ssent", 24, now, ["NVDA.US"])
        self.assertEqual((rows[0]["value"], rows[0]["status"]), (None, "not_polled"))

    def test_svel_small_base_is_na(self):
        now = time.time()
        sf.save_mentions([{"ticker": "CRM", "mentions": 84, "mentions_24h": 1}, {"ticker": "NVDA", "mentions": 150, "mentions_24h": 100}], now)
        rows, _ = newstrends.social_rows("svel", 24, now, None)
        by = {r["ticker"]: r for r in rows}
        self.assertEqual((by["CRM.US"]["value"], by["CRM.US"]["status"]), (None, "small_base"))
        self.assertAlmostEqual(by["NVDA.US"]["value"], 0.5)


if __name__ == "__main__":
    unittest.main()
