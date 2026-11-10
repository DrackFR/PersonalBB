"""NSIG news signals on synthetic feeds: acceleration, dedup, multi-source threshold, themes, price alignment and
insufficient history (null, never zero). Offline."""

import json
import time
import unittest
from datetime import datetime, timedelta, timezone

import _isolation  # noqa: F401  (temp state/data dirs before importing the worker)

from personalbb_worker import newsfeed, newssignals as ns, store

DAY = 86400.0
BRT = timezone(timedelta(hours=-3))
# A fixed "now": Tuesday 2026-11-10 15:00 Brasília.
NOW = datetime(2026, 11, 10, 15, 0, tzinfo=BRT).timestamp()

_n = [0]


def item(title, publisher="InfoMoney", at=NOW, tickers=(), cluster=None, source=None):
    _n[0] += 1
    key = f"k{_n[0]}"
    return ns.item_of({"key": key, "source": source or publisher.lower(), "category": None, "title": title,
                       "url": f"https://example.test/{key}", "summary": None, "published_at": None, "collected_at": None,
                       "tickers": list(tickers), "topics": [], "cluster_key": cluster or key}, publisher, "imprensa", at)


def filler(days, per_day=20, start=1, skip=()):
    """Untagged items that give the feed coverage on days start..days before NOW (spread through the day)."""
    out = []
    for d in range(start, days + 1):
        if d in skip:
            continue
        for k in range(per_day):
            out.append(item(f"Assunto geral numero {d} {k} sem empresa", "Valor", NOW - d * DAY + 1800 + k * 3600 * 23 / per_day))
    for k in range(per_day):  # today too
        out.append(item(f"Assunto de hoje {k}", "Valor", NOW - 23 * 3600 + k * 3600))
    return out


def ticker_story(title, at, publisher="InfoMoney", ticker="PETR4", cluster=None):
    return item(title, publisher, at, (ticker,), cluster)


class AccelerationTest(unittest.TestCase):
    def test_spike_against_own_baseline(self):
        items = filler(30)
        # baseline: one story a day on PETR for 30 days, published around 10:00
        items += [ticker_story(f"Petrobras rotina dia {d}", NOW - d * DAY - 5 * 3600) for d in range(1, 31)]
        # the last 24 h: eight distinct events from distinct outlets
        items += [ticker_story(f"Petrobras fato novo {k}", NOW - k * 2400, f"Outlet{k}") for k in range(8)]
        items.sort(key=lambda x: x["at"])
        ev = ns.build_events(items)
        arts = ns.articles_by_code(ev)["PETR"]
        acc = ns.acceleration(arts, [i["at"] for i in items], NOW, 24)
        self.assertEqual(acc["status"], "ok")
        self.assertEqual(acc["recent"], 8)
        self.assertAlmostEqual(acc["mean"], 1.0)
        self.assertAlmostEqual(acc["z"], (8 - 1) / 1.0)  # σ = 0, √μ = 1 → floor 1
        self.assertTrue(acc["signal"])
        self.assertAlmostEqual(acc["ratio"], 9 / 2)
        out = ns.rank(items, NOW, 24)
        self.assertEqual(out["rows"][0]["code"], "PETR")
        self.assertTrue(out["rows"][0]["signal"])

    def test_quiet_ticker_small_count_is_not_a_signal(self):
        items = filler(30) + [ticker_story("Vale nova mina", NOW - 3600, ticker="VALE3"),
                              ticker_story("Vale dividendos", NOW - 7200, "Exame", ticker="VALE3")]
        items.sort(key=lambda x: x["at"])
        r = next(r for r in ns.rank(items, NOW)["rows"] if r["code"] == "VALE")
        self.assertEqual(r["recent"], 2)
        self.assertEqual(r["status"], "ok")
        self.assertFalse(r["signal"])  # z = 2 but R < 3

    def test_insufficient_history_is_null_not_zero(self):
        items = filler(5) + [ticker_story(f"Petrobras fato {k}", NOW - k * 3600, f"O{k}") for k in range(6)]
        items.sort(key=lambda x: x["at"])
        r = ns.rank(items, NOW)["rows"][0]
        self.assertEqual(r["status"], "insufficient_history")
        self.assertEqual(r["recent"], 6)
        for k in ("z", "ratio", "mean", "signal"):
            self.assertIsNone(r[k], k)
        self.assertIn("pt", r["reason"])

    def test_windows_without_feed_coverage_are_dropped(self):
        # 30 days of history but the worker was off on 20 of them: only 8 covered baseline days (2-4, 25-29) < 14
        items = filler(30, skip=set(range(5, 25)))
        items += [ticker_story(f"Petrobras fato {k}", NOW - k * 3600, f"O{k}") for k in range(5)]
        items.sort(key=lambda x: x["at"])
        acc = ns.acceleration(ns.articles_by_code(ns.build_events(items))["PETR"], [i["at"] for i in items], NOW, 24)
        self.assertEqual(acc["base_n"], 8)
        self.assertEqual(acc["status"], "insufficient_history")
        # a day with a trickle (worker started late) is low coverage too
        thin = filler(30, skip={3}) + [item("so um", "Valor", NOW - 3 * DAY)]
        thin.sort(key=lambda x: x["at"])
        ok, _ = ns.covered([i["at"] for i in thin], ns.baseline_windows(NOW, 24))
        self.assertEqual(ok.count(False), 1)

    def test_hour_window_uses_same_clock_slot(self):
        wins = ns.baseline_windows(NOW, 6)
        self.assertEqual(len(wins), 28)
        self.assertEqual(wins[0], (NOW - 6 * 3600 - DAY, NOW - DAY))
        with self.assertRaises(ValueError):
            ns.acceleration([], [], NOW, 7)


class DedupTest(unittest.TestCase):
    def test_updates_and_copies_count_once(self):
        c = "cluster-1"
        items = [
            ticker_story("Petrobras anuncia dividendos de R$ 15 bilhões", NOW - 5 * 3600, "InfoMoney", cluster=c),
            ticker_story("Petrobras anuncia dividendos de R$ 15 bilhões; ações sobem", NOW - 4 * 3600, "InfoMoney", cluster=c),  # update
            ticker_story("Petrobras anuncia dividendos de R$ 15 bilhões", NOW - 3 * 3600, "Exame", cluster=c),  # wire copy
            ticker_story("Estatal vai pagar R$ 15 bi em proventos a acionistas", NOW - 2 * 3600, "Valor", cluster=c),
        ]
        ev = ns.build_events(items)
        self.assertEqual(len(ev), 1)
        self.assertEqual(sorted(ev[0]["indep"]), ["InfoMoney", "Valor"])
        self.assertEqual([x["publisher"] for x in ev[0]["copies"]], ["Exame"])
        self.assertEqual(len(ns.articles_by_code(ev)["PETR"]), 2)

    def test_identical_headlines_merge_clusters(self):
        items = [ticker_story("Vale conclui venda de ativo", NOW - 3600, "A", "VALE3", cluster="x"),
                 ticker_story("VALE conclui venda de ativo!", NOW - 1800, "B", "VALE3", cluster="y")]
        ev = ns.build_events(items)
        self.assertEqual(len(ev), 1)
        self.assertEqual(list(ev[0]["indep"]), ["A"])  # B is a near-copy of A's headline


class MultiSourceTest(unittest.TestCase):
    def _event(self, offsets, cluster):
        heads = ["Copom eleva a Selic para 12%", "Banco Central sobe juros em meio ponto", "BC aumenta taxa básica",
                 "Selic vai a 12% ao ano após decisão", "Juros sobem de novo no país"]
        return [item(f"{heads[i]} ({cluster})", f"Outlet{i}", NOW - 30 * 3600 + h * 3600, ("BBAS3",), cluster) for i, h in enumerate(offsets)]

    def test_threshold_and_time_window(self):
        three = self._event([0, 1, 2], "e3")
        two = self._event([0, 1], "e2")
        late = self._event([0, 1, 26], "el")  # the third outlet 26 h after the first item: outside the 24 h window
        items = sorted(three + two + late, key=lambda x: x["at"])
        out = ns.rank(items, NOW, 24, min_sources=3)
        self.assertEqual([e["id"] for e in out["events"]], ["e3"])
        self.assertEqual(out["events"][0]["n_sources"], 3)
        self.assertEqual(len(ns.rank(items, NOW, 24, min_sources=2)["events"]), 3)
        late_ev = next(e for e in ns.build_events(items) if e["id"] == "el")
        self.assertEqual(ns.independent_within(late_ev), ["Outlet0", "Outlet1"])
        story = out["events"][0]["story"]
        self.assertEqual(story["publisher"], "Outlet0")
        self.assertEqual([o["publisher"] for o in story["others"]], ["Outlet1", "Outlet2"])


class ThemeTest(unittest.TestCase):
    def test_repeated_terms_with_lift(self):
        recent = [item(t, "A", NOW - k * DAY - 3600) for k, t in enumerate([
            "Guerra tarifária pressiona exportadores", "Exportadores sentem guerra tarifária", "Nova rodada da guerra tarifária",
            "Petróleo recua", "Dólar fecha estável"])]
        base = [item(f"Petróleo e dólar no dia {k}", "A", NOW - (8 + k) * DAY) for k in range(12)]
        events = ns.build_events(sorted(recent + base, key=lambda x: x["at"]))
        th = ns.themes(events, NOW)
        self.assertTrue(th["lift_applied"])
        self.assertEqual(th["themes"][0]["events"], 3)
        self.assertIn("guerra tarifaria", th["themes"][0]["terms"])  # the bigram leads the theme
        self.assertEqual(len(th["themes"]), 1)  # 'guerra', 'tarifaria', 'exportadores'… joined, not separate themes
        labels = " ".join(t["label"] for t in th["themes"])
        self.assertNotIn("petroleo", labels)  # always there in the base: no lift

    def test_terms(self):
        self.assertEqual(ns.terms_of("PETR4: Petrobras sobe 3% com petróleo"), {"petrobras", "petroleo", "petrobras petroleo"})


class PriceAlignTest(unittest.TestCase):
    def bars(self, n=40):
        d0 = datetime(2026, 9, 1)
        out, k = [], 0
        while len(out) < n:
            d = d0 + timedelta(days=k)
            k += 1
            if d.weekday() < 5:
                out.append({"date": d.date().isoformat(), "close": 10 + len(out) * 0.1, "volume": 1000 + (5000 if len(out) == n - 1 else 0)})
        return out

    def test_relvol_and_session_alignment(self):
        fr = ns.price_frame(self.bars())
        self.assertIsNone(fr[0]["ret"])
        self.assertIsNone(fr[5]["relvol"])  # fewer than 10 sessions of history
        self.assertTrue(fr[-1]["abnormal"])
        sessions = [r["date"] for r in fr]
        fri = datetime(2026, 10, 23, 19, 0, tzinfo=BRT).timestamp()  # Friday after 18:00 → Monday
        self.assertEqual(ns.session_of(fri, sessions), "2026-10-26")
        sat = datetime(2026, 10, 24, 10, 0, tzinfo=BRT).timestamp()
        self.assertEqual(ns.session_of(sat, sessions), "2026-10-26")
        morning = datetime(2026, 10, 23, 9, 0, tzinfo=BRT).timestamp()
        self.assertEqual(ns.session_of(morning, sessions), "2026-10-23")
        self.assertIsNone(ns.session_of(NOW + 30 * DAY, sessions))

    def test_sessions_before_the_feed_have_no_count(self):
        fr = ns.price_frame(self.bars())
        feed_start = datetime(2026, 10, 1, 9, 0, tzinfo=BRT).timestamp()
        feed = [feed_start + k * 3 * 3600 for k in range(8 * 30)]
        out = ns.align(fr, [feed_start + 3600], [feed_start + 3600], feed)
        before = [r for r in out["rows"] if r["date"] < "2026-10-01"]
        self.assertTrue(before and all(r["articles"] is None and not r["covered"] for r in before))
        self.assertEqual(next(r for r in out["rows"] if r["date"] == "2026-10-01")["articles"], 1)
        self.assertEqual(next(r for r in out["rows"] if r["date"] == "2026-10-02")["articles"], 0)
        self.assertEqual(out["cooccurrence"]["status"], "ok")  # ≥ 10 covered sessions
        short = ns.align(fr[:12], [], [], feed)
        self.assertEqual(short["cooccurrence"]["status"], "insufficient_history")


class RouteTest(unittest.TestCase):
    def setUp(self):
        conn = newsfeed._db()
        conn.execute("DELETE FROM news_item")
        now = time.time()
        rows = []
        for d in range(0, 20):
            for k in range(10):
                at = datetime.fromtimestamp(now - d * DAY - k * 3600 - 60, timezone.utc).isoformat().replace("+00:00", "Z")
                tick = ["ITUB4"] if k == 0 else []
                rows.append((f"r{d}-{k}", "infomoney", None, f"Manchete {d} {k} Itaú" if tick else f"Outro {d} {k}",
                             f"https://example.test/{d}/{k}", None, at, at, "[]", json.dumps(tick), None, None))
        rows.append(("off", "valor", None, "Patrocinado ITUB4", "https://example.test/off", None, rows[0][6], rows[0][6], "[]",
                     '["ITUB4"]', None, "patrocinado"))
        conn.executemany("INSERT INTO news_item VALUES (?,?,?,?,?,?,?,?,?,?,?,?)", rows)
        conn.commit()

    def test_routes(self):
        out = ns.h_nsig({"prices": "0"})
        self.assertEqual(out["universe"], "feed")
        r = next(x for x in out["rows"] if x["code"] == "ITUB")
        self.assertEqual(r["recent"], 1)
        self.assertEqual(r["status"], "ok")  # 19 covered days of baseline
        listed = ns.h_nsig({"prices": "0", "tickers": "VALE3,ITUB4"})
        self.assertEqual(listed["universe"], "list")
        self.assertEqual({x["code"] for x in listed["rows"]}, {"VALE", "ITUB"})  # listed names stay, even without news
        self.assertEqual({x["ticker"] for x in listed["rows"]}, {"VALE3", "ITUB4"})
        vale = next(x for x in listed["rows"] if x["code"] == "VALE")
        self.assertEqual((vale["recent"], vale["z"]), (0, 0.0))  # covered history and no news: a real zero, not n/a
        bars = [{"date": (datetime.now(BRT).date() - timedelta(days=k)).isoformat(), "close": 30.0, "volume": 100}
                for k in range(60, -1, -1)]
        det = ns.h_nsig_ticker({}, "ITUB4", prices_fn=lambda t: {"bars": bars, "sources": ["test"]})
        self.assertEqual(det["code"], "ITUB")
        self.assertEqual(len(det["daily"]), 60)
        self.assertEqual(len(det["hourly"]), 48)
        self.assertEqual(det["price_source"], "test")
        self.assertTrue(det["sessions"]["rows"])
        self.assertNotIn("off", [s["key"] for s in det["stories"]])  # off-topic items never count
        with self.assertRaises(ValueError):
            ns.h_nsig({"window": "5"})


class ExposureTest(unittest.TestCase):
    def test_list_ranking_is_personal_feed_and_ticker_are_public(self):
        from personalbb_worker import ai_exposure as X
        rank_p, tick_p = r"^/api/nsig$", r"^/api/nsig/([A-Za-z0-9.\-^]+)$"
        self.assertIsNone(X.route_reason(rank_p, {"window": "24"}, False))
        self.assertIsNotNone(X.route_reason(rank_p, {"tickers": "PETR4,VALE3"}, False))
        self.assertIsNone(X.route_reason(rank_p, {"tickers": "PETR4,VALE3"}, True))
        self.assertIsNone(X.route_reason(tick_p, {}, False, ("PETR4",)))
        self.assertEqual({p for p, _ in ns.ROUTES_GET}, {rank_p, tick_p})


if __name__ == "__main__":
    unittest.main()
