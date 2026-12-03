"""NTRD news trends (newstrends.py), offline: periods and validation, story merging across the two news stores, B3
class merge, sentiment means (no-hit stories outside the mean, n/a when none scored), ordering per side, headline
choice, AVAT, Δ price basis per period and the 8-hour change from 1-hour bars, scanner parsing (nulls stay null), the
generalised acceleration and the daily pageview statistics, bucketed series, the ASK class and the fixtures answer."""

import _isolation  # noqa: F401  (must stay the first import: temp state/data dirs before importing the worker)

import json
import unittest
from datetime import datetime, timedelta, timezone
from unittest import mock

from personalbb_worker import ai_exposure, bi_feed, config, newsfeed, newssignals, newstrends as nt, store
from personalbb_worker.sources import wikimedia

H = 3600.0
DAY = 86400.0
NOW = datetime(2026, 12, 3, 15, 0, tzinfo=timezone.utc).timestamp()


def it(key, at, tickers, title, cluster=None):
    return {"key": key, "cluster": cluster or key, "at": at, "tickers": list(tickers), "title": title}


def story(key, tickers, title, score=0.0, summary=None, latest=None):
    return {"key": key, "tickers": list(tickers), "title": title, "summary": summary, "rank": {"score": score, "parts": {}},
            "latest": latest or "2026-12-03T14:00:00Z", "published_at": latest or "2026-12-03T14:00:00Z"}


class Basics(unittest.TestCase):
    def test_periods_and_choices(self):
        self.assertEqual([nt.period_hours(p) for p in ("1h", "4h", "8H", "1d", "1w")], [1, 4, 8, 24, 168])
        self.assertEqual(nt.period_hours(None), 8)
        with self.assertRaises(ValueError):
            nt.period_hours("2d")
        with self.assertRaises(ValueError):
            nt.check_choice("measure", "price", nt.MEASURES, "nsent")
        self.assertEqual(nt.check_choice("side", None, nt.SIDES, "pos"), "pos")

    def test_ids(self):
        self.assertEqual(nt.norm_id("petr4"), "PETR4")
        self.assertEqual(nt.norm_id("AAPL"), "AAPL.US")
        self.assertEqual(nt.norm_id("NVDA.US"), "NVDA.US")
        self.assertEqual(nt.norm_id("BTC-USD.CRYPTO"), "BTC-USD.CRYPTO")
        self.assertEqual(nt.norm_id("BRK-B"), "BRK-B.US")

    def test_avat(self):
        self.assertAlmostEqual(nt.avat(1.8913), 0.8913)
        self.assertIsNone(nt.avat(None))
        self.assertIsNone(nt.avat("x"))
        self.assertIsNone(nt.avat(float("nan")))


class Stories(unittest.TestCase):
    def test_merge_across_stores_and_classes(self):
        items = [it("n1", NOW - 3 * H, ["PETR4"], "Petrobras aprova recompra de ações"),
                 it("b1", NOW - 2 * H, ["PETR3"], "Petrobras aprova recompra de ações!", cluster="bi:x"),   # same headline, other store
                 it("n2", NOW - H, ["PETR4"], "Petrobras: nova descoberta no pré-sal", cluster="c2"),
                 it("n3", NOW - H + 60, [], "Petrobras: nova descoberta no pre-sal", cluster="c2"),         # same cluster
                 it("b2", NOW - 30 * 60, ["NVDA.US"], "Nvidia rises", cluster="bi:y")]                      # short title: never joined
        gs = nt.story_groups(items)
        self.assertEqual(len(gs), 3)
        times, names = nt.story_counts(gs)
        self.assertEqual(len(times["PETR"]), 2)
        self.assertEqual(times["PETR"][0], NOW - 3 * H)  # dated at its first item
        self.assertEqual(names["PETR"], {"PETR3", "PETR4"})
        self.assertEqual(nt.representative(names["PETR"]), "PETR4")
        self.assertEqual(times["NVDA.US"], [NOW - 30 * 60])

    def test_sentiment_mean_ignores_no_hit_and_na_when_none_scored(self):
        sts = [story("a", ["PETR4"], "up", 1), story("b", ["PETR3"], "flat", 2), story("c", ["PETR4"], "down", 3),
               story("d", ["VALE3"], "none", 4)]
        scores = {"a": 0.6, "b": None, "c": -0.2, "d": None}
        out = nt.sentiment_by_ticker(sts, lambda s: scores[s["key"]])
        self.assertAlmostEqual(out["PETR"]["value"], 0.2)
        self.assertEqual((out["PETR"]["n"], out["PETR"]["n_scored"]), (3, 2))
        self.assertEqual(out["PETR"]["best_pos"][1]["key"], "a")
        self.assertEqual(out["PETR"]["best_neg"][1]["key"], "c")
        self.assertIsNone(out["VALE"]["value"])
        self.assertEqual(out["VALE"]["n"], 1)

    def test_pick_headline(self):
        sts = [story("a", ["PETR4"], "x", 3.0), story("b", ["PETR4"], "y", 7.0), story("c", ["PETR4"], "z", 5.0)]
        self.assertEqual(nt.pick_headline(sts)["key"], "b")
        sent = {"best_pos": (0.5, sts[2]), "best_neg": (-0.4, sts[0])}
        self.assertEqual(nt.pick_headline(sts, "pos", sent)["key"], "c")
        self.assertEqual(nt.pick_headline(sts, "neg", sent)["key"], "a")
        self.assertEqual(nt.pick_headline(sts, "neg", {"best_pos": None, "best_neg": None})["key"], "b")
        self.assertIsNone(nt.pick_headline([]))

    def test_lexicon_score_is_cached_and_none_without_hits(self):
        s = {"key": "k1", "title": "Petrobras anuncia recompra de ações", "summary": None}
        a = nt.score_story(s)
        self.assertIsNotNone(a)
        self.assertGreater(a, 0)
        self.assertIsNone(nt.score_story({"key": "k2", "title": "Reunião marcada para quinta", "summary": None}))


class Ordering(unittest.TestCase):
    def rows(self):
        return [{"ticker": "A", "value": 0.5, "n": 2, "z": 1.0}, {"ticker": "B", "value": 0.5, "n": 9, "z": -2.0},
                {"ticker": "C", "value": -0.3, "n": 1, "z": None}, {"ticker": "D", "value": None, "n": 4, "z": 0.5}]

    def test_pos_neg_ties_by_n(self):
        self.assertEqual([r["ticker"] for r in nt.order(self.rows(), "pos", "nsent")], ["B", "A", "C", "D"])
        self.assertEqual([r["ticker"] for r in nt.order(self.rows(), "neg", "nsent")], ["C", "B", "A", "D"])

    def test_volume_neg_is_by_z(self):
        self.assertEqual([r["ticker"] for r in nt.order(self.rows(), "neg", "nvol")], ["B", "D", "A", "C"])

    def test_one_sided_feed_ranking(self):
        ids = lambda rows: sorted(r["ticker"] for r in rows)
        self.assertEqual(ids(nt.one_sided(self.rows(), "pos", "nsent")), ["A", "B"])
        self.assertEqual(ids(nt.one_sided(self.rows(), "neg", "nsent")), ["C"])
        self.assertEqual(ids(nt.one_sided(self.rows(), "pos", "nvol")), ["A", "B", "C", "D"])  # Most Active: every count
        self.assertEqual(ids(nt.one_sided(self.rows(), "neg", "nvol")), [r["ticker"] for r in self.rows() if (r["z"] or 0) < 0])

    def test_bar_scale(self):
        self.assertEqual(nt.bar_scale(self.rows()), 0.5)
        self.assertIsNone(nt.bar_scale([{"value": None}]))


class Market(unittest.TestCase):
    def test_basis_per_period(self):
        scan = {"change": 1.5, "change|60": -0.25, "change|240": 0.75, "Perf.W": 4.0, "update_mode": "delayed_streaming_900"}
        got = {p: nt.px_change(p, scan) for p in ("1h", "4h", "1d", "1w")}
        self.assertAlmostEqual(got["1h"]["chg"], -0.0025)
        self.assertAlmostEqual(got["4h"]["chg"], 0.0075)
        self.assertAlmostEqual(got["1d"]["chg"], 0.015)
        self.assertAlmostEqual(got["1w"]["chg"], 0.04)
        self.assertEqual([got[p]["basis"] for p in ("1h", "4h", "1d", "1w")], ["60m", "240m", "day", "week"])
        self.assertEqual(got["1d"]["delayed"], "delayed_streaming_900")
        self.assertIsNone(nt.px_change("1h", {"change|60": None})["chg"])
        self.assertIsNone(nt.px_change("1d", None)["chg"])

    def test_8h_from_hourly_bars_across_the_night(self):
        # session bars 13:00–19:00 UTC yesterday, then 13:00 and 14:00 today; now = 15:00
        y = NOW - DAY
        bars = [{"time": y - 2 * H + k * H, "close": 100 + k} for k in range(7)]          # 13:00 … 19:00 yesterday
        bars += [{"time": NOW - 2 * H, "close": 110.0}, {"time": NOW - H, "close": 111.0}]
        # now − 8 h = 07:00 today: the last bar that ended by then is yesterday's 19:00 bar (close 106)
        self.assertAlmostEqual(nt.change_8h(bars, NOW), 111 / 106 - 1)
        self.assertIsNone(nt.change_8h(bars[-2:], NOW))  # nothing old enough
        self.assertIsNone(nt.change_8h([], NOW))
        # no trading in the last 8 hours: no move (a real 0, the same close)
        self.assertEqual(nt.change_8h(bars[:7], y + 15 * H), 0.0)
        self.assertTrue(nt.idle_8h(bars[:7], y + 15 * H))  # closed: a real 0, marked
        self.assertFalse(nt.idle_8h(bars, NOW))
        self.assertFalse(nt.idle_8h([], NOW))

    def test_scan_parse_keeps_nulls(self):
        ask = {"AAPL.US": ["NASDAQ:AAPL", "NYSE:AAPL"], "PETR4": ["BMFBOVESPA:PETR4"], "XXXX.US": ["NASDAQ:XXXX"]}
        rows = [{"symbol": "NASDAQ:AAPL", **{c: None for c in nt.SCAN_COLS}, "description": "Apple Inc", "change": 0.5},
                {"symbol": "BMFBOVESPA:PETR4", **{c: None for c in nt.SCAN_COLS}, "relative_volume_intraday|5": 1.8913}]
        got = nt.parse_scan(rows, ask)
        self.assertEqual(set(got), {"AAPL.US", "PETR4"})
        self.assertIsNone(got["AAPL.US"]["change|60"])
        self.assertEqual(got["AAPL.US"]["description"], "Apple Inc")

    def test_scan_posts_once_and_caches(self):
        nt._px.clear()
        calls = []

        def post(body):
            calls.append(body)
            self.assertNotIn("markets", body)
            return {"totalCount": 1, "data": [{"s": "NASDAQ:AAPL", "d": ["Apple Inc", 190.0, 1.0, 0.1, 0.2, 2.0, 1.25, "delayed_streaming_900", "USD"]}]}
        a = nt.scan(["AAPL.US", "PETR4", "NOPE"], post)
        b = nt.scan(["AAPL.US"], post)
        self.assertEqual(len(calls), 1)
        self.assertEqual(a["AAPL.US"]["relative_volume_intraday|5"], 1.25)
        self.assertEqual(a["PETR4"], {})   # asked, not answered: empty, never a zero
        self.assertNotIn("NOPE", a)        # not mappable: not asked
        self.assertEqual(b["AAPL.US"]["description"], "Apple Inc")

    def test_enrich_market_isolated_failures(self):
        rows = [{"ticker": "AAPL.US"}, {"ticker": "PETR4", "name": "Petrobras"}]
        err = nt.enrich_market(rows, "1d", scan_fn=lambda ids: {"AAPL.US": {"description": "Apple", "change": 2.0, "relative_volume_intraday|5": 0.5}})
        self.assertIsNone(err)
        self.assertEqual(rows[0]["name"], "Apple")
        self.assertAlmostEqual(rows[0]["px"]["chg"], 0.02)
        self.assertAlmostEqual(rows[0]["avat"], -0.5)
        self.assertIsNone(rows[1]["px"]["chg"])
        self.assertIsNone(rows[1]["avat"])

        def boom(ids):
            raise RuntimeError("scanner down")
        rows = [{"ticker": "AAPL.US"}]
        err = nt.enrich_market(rows, "8h", scan_fn=boom, px8_fn=lambda ids: {"AAPL.US": (0.01, None)})
        self.assertIn("scanner down", err)
        self.assertEqual(rows[0]["px"], {"chg": 0.01, "basis": "8h", "delayed": None, "error": None})


class Generalised(unittest.TestCase):
    def test_acceleration_any_window_keeps_nsig_validation(self):
        with self.assertRaises(ValueError):
            newssignals.acceleration([], [], NOW, 8)
        feed = sorted(NOW - d * DAY - k * H for d in range(0, 30) for k in range(0, 24, 2))
        arts = sorted([NOW - d * DAY - 3 * H for d in range(1, 29)] + [NOW - H * k for k in range(1, 6)])
        a = newssignals.acceleration(arts, feed, NOW, 8, 28, any_window=True)
        self.assertEqual(a["status"], "ok")
        self.assertEqual(a["recent"], 5 + 0)
        w = newssignals.acceleration(arts, feed, NOW, 168, 49, any_window=True, min_base=5)
        self.assertEqual(w["base_windows"], 7)
        self.assertIn(w["status"], ("ok", "insufficient_history"))
        with self.assertRaises(ValueError):
            newssignals.acceleration(arts, feed, NOW, 30, any_window=True)
        short = newssignals.acceleration(arts, feed[-30:], NOW, 8, 28, any_window=True)
        self.assertEqual(short["status"], "insufficient_history")
        self.assertIsNone(short["z"])

    def test_daily_pageview_stats(self):
        d0 = datetime(2026, 10, 1)
        rows = [{"date": (d0 + timedelta(days=i)).date().isoformat(), "views": 1000} for i in range(40)]
        rows[-1]["views"] = 3000
        plain = wikimedia.compute_attention(rows)
        self.assertNotIn("z_1d", plain)  # default unchanged
        st = wikimedia.compute_attention(rows, daily=True)
        self.assertAlmostEqual(st["ratio_1d"], 3.0)
        self.assertEqual(st["avg_base_1d"], 1000.0)
        self.assertGreater(st["z_1d"], 2)
        short = wikimedia.compute_attention(rows[-10:], daily=True)
        self.assertIsNone(short["z_1d"])

    def test_reader_row(self):
        d = {"article": "Petrobras", "last_views": 3000, "z_1d": 63.2, "ratio_1d": 3.0, "avg_base_1d": 1000.0, "z_7d": 1.1,
             "ratio_7d": 1.29, "avg_base": 1000.0, "avg_7d": 1290.0, "last_date": "2026-12-02"}
        r = nt.reader_row(d, 8)
        self.assertAlmostEqual(r["value"], 2.0)
        self.assertEqual(r["z"], 63.2)
        w = nt.reader_row(d, 168)
        self.assertAlmostEqual(w["value"], 0.29)
        self.assertIsNone(nt.reader_row({"article": None, "error": "x"}, 8)["value"])
        self.assertIsNone(nt.reader_row({"article": "A", "ratio_1d": None}, 24)["value"])


class Series(unittest.TestCase):
    def test_buckets_count_mean_net_and_gaps(self):
        start, end = NOW - 6 * H, NOW
        pts = [(NOW - 5.5 * H, 1), (NOW - 5.2 * H, 1), (NOW - 0.5 * H, 1)]
        s = nt.bucket_series(pts, start, end, 1, "count", covered=lambda a, b: a < NOW - 3 * H or a >= NOW - H)
        self.assertEqual([x["value"] for x in s], [2, 0, 0, None, None, 1])
        m = nt.bucket_series([(NOW - 5 * H, 0.5), (NOW - 5 * H, None), (NOW - 4.5 * H, -0.1)], start, end, 6, "mean")
        self.assertAlmostEqual(m[0]["value"], 0.2)
        self.assertEqual(m[0]["n"], 3)
        net = nt.bucket_series([(NOW - H, 1), (NOW - H, 1), (NOW - H, -1), (NOW - H, 0)], start, end, 6, "net")
        self.assertAlmostEqual(net[-1]["value"], 1 / 3)  # 6-hour buckets aligned to UTC multiples of 6 h


class Routes(unittest.TestCase):
    def test_fixtures_answer_shape(self):
        with mock.patch.object(config, "MODE", "fixtures"):
            d = nt.h_ntrd({"measure": "nsent", "period": "8h", "side": "pos"})
            neg = nt.h_ntrd({"measure": "nsent", "period": "8h", "side": "neg"})
            soc = nt.h_ntrd({"measure": "ssent", "period": "1d"})
            det = nt.h_ntrd_ticker({"measure": "nvol"}, "PETR4")
        self.assertEqual(d["source"], "FIXTURE")
        self.assertGreaterEqual(len(d["rows"]), 18)
        vals = [r["value"] for r in d["rows"]]
        self.assertEqual(vals, sorted(vals, reverse=True))
        self.assertEqual([r["value"] for r in neg["rows"]], sorted(r["value"] for r in neg["rows"]))
        self.assertEqual([r["rank"] for r in d["rows"]], list(range(1, len(d["rows"]) + 1)))
        r = d["rows"][0]
        for k in ("ticker", "code", "name", "value", "n", "px", "avat", "headline", "via", "status"):
            self.assertIn(k, r)
        self.assertTrue(any(x["headline"] is None for x in d["rows"]), "a row without a headline shows the empty state")
        self.assertTrue(any(x["avat"] is not None and x["avat"] > 1000 for x in d["rows"]), "a k%-sized AVAT for the formatter")
        self.assertTrue(any(x["via"] for x in soc["rows"]))
        self.assertTrue(det["series"])
        json.dumps(d)

    def test_validation(self):
        with self.assertRaises(ValueError):
            nt.h_ntrd({"measure": "price"})
        with self.assertRaises(ValueError):
            nt.h_ntrd({"period": "3h"})

    def test_ask_class(self):
        if "newstrends" not in ai_exposure.ROUTES:
            self.skipTest("ai_exposure wiring for newstrends not applied yet")
        self.assertEqual(ai_exposure.route_class(r"^/api/ntrd$"), ai_exposure.PERSONAL)
        self.assertEqual(ai_exposure.route_class(r"^/api/ntrd/([A-Za-z0-9.\-^]+)$"), ai_exposure.PUBLIC)
        when = ai_exposure.PUBLIC_WHEN[r"^/api/ntrd$"]
        self.assertTrue(when({}, ()))
        self.assertFalse(when({"tickers": "PETR4,VALE3"}, ()))
        side = ai_exposure.SIDE_EFFECT_WHEN[r"^/api/ntrd$"]
        self.assertTrue(side({"poll": "1"}, ()))
        self.assertFalse(side({}, ()))


class ComputeOnTheStore(unittest.TestCase):
    """nvol and nsent end to end on rows written to the throwaway database (news_item and bi_item)."""

    def setUp(self):
        newsfeed._db()
        bi_feed._db()
        conn = store.db()
        conn.execute("DELETE FROM news_item")
        conn.execute("DELETE FROM bi_item")
        conn.commit()
        nt._items.clear()
        nt._mem.clear()

    def _news(self, key, at, tickers, title, cluster=None):
        cols = [r[1] for r in store.db().execute("PRAGMA table_info(news_item)")]
        row = {c: None for c in cols}
        iso = datetime.fromtimestamp(at, timezone.utc).isoformat()
        row.update(key=key, source=newsfeed.SOURCES[2][0], title=title, url=f"https://example.test/{key}", published_at=iso,
                   collected_at=iso, tickers=json.dumps(tickers), topics="[]", cluster_key=cluster or key)
        store.db().execute(f"INSERT INTO news_item({','.join(row)}) VALUES ({','.join('?' * len(row))})", tuple(row.values()))

    def test_nvol_counts_stories_and_lists_keep_every_name(self):
        import time as _t
        now = _t.time()
        for d in range(0, 30):
            for k in range(0, 24, 3):
                self._news(f"f{d}-{k}", now - d * DAY - k * H - 600, [], f"Assunto geral {d} {k} sem empresa nenhuma")
        for d in range(1, 29):
            self._news(f"p{d}", now - d * DAY - 2 * H, ["PETR4"], f"Petrobras rotina numero {d} do dia")
        for k in range(6):
            self._news(f"n{k}", now - (k + 1) * 600, ["PETR4" if k % 2 else "PETR3"], f"Petrobras notícia quente número {k} hoje")
        store.db().commit()
        with mock.patch.object(nt, "period_stories", return_value=[]), mock.patch.object(nt, "enrich_market", return_value=None):
            d = nt.compute("nvol", "8h", "pos", 50, [], 1)
            lst = nt.compute("nvol", "8h", "pos", 50, ["PETR3", "WEGE3"], 1)
        self.assertEqual(d["rows"][0]["code"], "PETR")
        self.assertEqual(d["rows"][0]["value"], 6)
        self.assertEqual(d["rows"][0]["status"], "ok")
        self.assertGreater(d["rows"][0]["z"], 2)
        self.assertEqual({r["ticker"] for r in lst["rows"]}, {"PETR3", "WEGE3"})
        wege = next(r for r in lst["rows"] if r["ticker"] == "WEGE3")
        self.assertEqual((wege["value"], wege["status"]), (0, "ok"))  # a covered feed with no story is a real zero
        self.assertEqual(lst["universe"], "list")

    def test_nsent_on_period_stories(self):
        sts = [story("a", ["PETR4"], "Petrobras anuncia recompra de ações", 4.0),
               story("b", ["PETR4"], "Petrobras marca reunião", 9.0),
               story("c", ["MGLU3"], "Magazine Luiza tem prejuízo e rebaixamento", 2.0)]
        with mock.patch.object(nt, "period_stories", return_value=sts), mock.patch.object(nt, "enrich_market", return_value=None):
            pos = nt.compute("nsent", "8h", "pos", 50, [], 1)
            neg = nt.compute("nsent", "8h", "neg", 50, [], 1)
        self.assertEqual(pos["rows"][0]["code"], "PETR")
        self.assertEqual(pos["rows"][0]["headline"]["key"], "a", "the headline explains the score, not the top-ranked story")
        self.assertEqual(pos["rows"][0]["n"], 2)
        self.assertEqual(neg["rows"][0]["code"], "MGLU")
        self.assertLess(neg["rows"][0]["value"], 0)


    def test_min_n_keeps_listed_names(self):
        sts = [story("a", ["PETR4"], "Petrobras anuncia recompra de ações", 4.0)]
        with mock.patch.object(nt, "period_stories", return_value=sts), mock.patch.object(nt, "enrich_market", return_value=None):
            lst = nt.compute("nsent", "8h", "pos", 50, ["PETR4", "VALE3"], 3)
            feed = nt.compute("nsent", "8h", "pos", 50, [], 3)
        by = {r["ticker"]: r for r in lst["rows"]}
        self.assertEqual(set(by), {"PETR4", "VALE3"}, "a list keeps every listed name")
        self.assertEqual((by["PETR4"]["status"], by["PETR4"]["value"]), ("few_items", None))
        self.assertIn("minimum 3", by["PETR4"]["reason"]["en"])
        self.assertEqual(by["VALE3"]["status"], "no_data")
        self.assertEqual(feed["rows"], [], "the feed ranking drops rows under the minimum")


class Px8Deadline(unittest.TestCase):
    def setUp(self):
        nt._px8.clear()

    def test_slow_fetches_finish_in_the_background(self):
        import threading
        import time as _t
        gate = threading.Event()
        calls = []
        bars = [{"time": NOW - k * H, "close": 100.0 + k} for k in range(12, 0, -1)]

        def fetch(i):
            calls.append(i)
            if i == "SLOW.US":
                gate.wait(5)
            return bars
        t0 = _t.time()
        out = nt.px8(["FAST.US", "SLOW.US"], fetch, deadline=0.3)
        self.assertLess(_t.time() - t0, 2.0)
        self.assertIsNone(out["FAST.US"][1])
        self.assertEqual(out["SLOW.US"], (None, "carregando / loading", False))
        again = nt.px8(["SLOW.US"], fetch, deadline=0.05)   # still running: not fetched twice
        self.assertEqual(again["SLOW.US"][1], "carregando / loading")
        self.assertEqual(calls.count("SLOW.US"), 1)
        gate.set()
        for _ in range(100):
            if "SLOW.US" not in nt._px8_pending:
                break
            _t.sleep(0.02)
        done = nt.px8(["SLOW.US"], fetch, deadline=0.05)
        self.assertIsNone(done["SLOW.US"][1])
        self.assertEqual(calls.count("SLOW.US"), 1, "the next request uses the background result")


class SingleFlight(unittest.TestCase):
    def test_same_key_computes_once(self):
        import threading
        import time as _t
        nt._mem.clear()
        n = []

        def slow(*a, **k):
            n.append(1)
            _t.sleep(0.3)
            return {"rows": []}
        with mock.patch.object(nt, "compute", side_effect=slow):
            outs = []
            ths = [threading.Thread(target=lambda: outs.append(nt.h_ntrd({"measure": "nvol"}))) for _ in range(3)]
            for th in ths:
                th.start()
            for th in ths:
                th.join(5)
        self.assertEqual(len(n), 1)
        self.assertEqual(len(outs), 3)
        nt._mem.clear()


if __name__ == "__main__":
    unittest.main()
