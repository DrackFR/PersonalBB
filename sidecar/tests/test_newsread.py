"""newsread.py (TNI, STNI, MNI, READ, NRR, NSEH, GPMR), offline: attention and score, cluster item counts from the news
store, filters and orders, companies across share classes, the ranking against the previous window, news by day, the
personal reading / read-later / search history (dedupe, caps, clearing) and the fixtures answers."""

import _isolation  # noqa: F401  (must stay the first import: temp state/data dirs before importing the worker)

import json
import time
import unittest
from datetime import datetime, timezone
from unittest import mock

from personalbb_worker import config, newsfeed, newspages, newsread as nr, store

NOW = time.time()


def iso(hours_ago: float) -> str:
    return datetime.fromtimestamp(NOW - hours_ago * 3600, timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


def story(key, hours_ago=1.0, tickers=(), topics=("mercados",), outlets=1, group="press", publisher="Valor", title=None, **extra):
    return {"key": key, "latest": iso(hours_ago), "published_at": iso(hours_ago), "tickers": list(tickers), "topics": list(topics), "outlets": outlets,
            "group": group, "publisher": publisher, "title": title or f"Matéria {key}", "summary": None, "authors": [], "others": [], "lang": "pt",
            "alert": False, **extra}


class Measures(unittest.TestCase):
    def test_attention(self):
        self.assertEqual(nr.size_of(1, 1), 1)
        self.assertEqual(nr.size_of(3, 7), 5)
        self.assertEqual(nr.half_life(8), 8.0)
        self.assertEqual(nr.half_life(168), 42.0)
        self.assertAlmostEqual(nr.attention(4, 8, 8.0), 2.0)
        self.assertAlmostEqual(nr.attention(4, -2, 8.0), 4.0)

    def test_periods(self):
        self.assertEqual(nr.period_of(None), "8h")
        self.assertEqual(nr.period_of("1W"), "1w")
        with self.assertRaises(ValueError):
            nr.period_of("2d")

    def test_measured_excludes_and_weights(self):
        items = [story("a", outlets=2), story("s", group="sport"), story("r", group="release"), story("p", group="policy", outlets=2),
                 story("n", topics=(), outlets=2), story("al", outlets=2, alert=True)]
        out = {s["key"]: s for s in nr.measured(items, 8, NOW, {"a": 4})}
        self.assertEqual(sorted(out), ["a", "al", "n", "p"])
        self.assertEqual((out["a"]["items"], out["a"]["size"]), (4, 3.0))
        self.assertLess(out["p"]["score"], out["al"]["score"])
        self.assertAlmostEqual(out["n"]["score"], out["n"]["attention"] * 0.5, places=2)
        self.assertAlmostEqual(out["al"]["score"], out["al"]["attention"] * 1.5, places=2)
        self.assertNotIn("attention", items[0])  # the cached story is not touched

    def test_company_classes(self):
        self.assertEqual(nr.company_key("PETR3"), nr.company_key("petr4"))
        self.assertEqual(nr.company_key("NVDA.US"), "NVDA.US")
        self.assertEqual(nr.representative(["PETR3", "PETR4"]), "PETR4")
        self.assertEqual(nr.representative(["BBAS3"]), "BBAS3")
        items = nr.measured([story("a", tickers=["PETR3", "PETR4"]), story("b", tickers=["PETR4"]), story("c", tickers=["VALE3"])], 8, NOW)
        groups = nr.stock_groups(items)
        self.assertEqual([(g["ticker"], g["n"]) for g in groups], [("PETR4", 2), ("VALE3", 1)])
        self.assertEqual(groups[0]["tickers"], ["PETR3", "PETR4"])

    def test_ranking_compares_windows(self):
        items = nr.measured([story("a", 1, ["PETR4"], outlets=3), story("b", 30, ["VALE3"], outlets=5), story("c", 2, ["VALE3"])], 48, NOW)
        out = nr.ranking(items, "company", 24, NOW)
        top = {r["id"]: r for r in out["top"]}
        self.assertEqual((top["PETR4"]["total"], top["PETR4"]["previous"], top["PETR4"]["change"]), (3.0, 0.0, 3.0))
        self.assertEqual((top["VALE3"]["total"], top["VALE3"]["previous"]), (1.0, 5.0))
        self.assertEqual([r["id"] for r in out["rising"]], ["PETR4"])
        self.assertEqual(top["VALE3"]["story"]["key"], "c")
        topics = nr.ranking(items, "topic", 24, NOW)["top"]
        self.assertEqual((topics[0]["id"], topics[0]["label"], topics[0]["n"]), ("mercados", "Mercados", 2))

    def test_by_day(self):
        items = nr.measured([story("a", 1), story("b", 1.1, outlets=4), story("c", 72)], 168, NOW)
        days = nr.by_day(items)
        self.assertEqual(sum(d["n"] for d in days.values()), 3)
        first = days[datetime.fromtimestamp(NOW - 1.1 * 3600, nr.BRT).date().isoformat()]
        self.assertEqual(first["titles"][0], "Matéria b")


class Feed(unittest.TestCase):
    def setUp(self):
        newsfeed._db()
        conn = store.db()
        conn.execute("DELETE FROM news_item")
        rows = [("v:1", "valor", "Petrobras aprova plano", 1.0, ["PETR4"], "c1"), ("i:1", "infomoney", "Petrobras aprova o plano", 0.8, ["PETR4"], "c1"),
                ("i:2", "infomoney", "Petrobras aprova o plano hoje", 0.5, ["PETR4"], "c1"), ("v:2", "valor", "Vale revisa meta", 2.0, ["VALE3"], "c2")]
        for key, source, title, ago, tickers, cluster in rows:
            conn.execute("INSERT INTO news_item VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
                         (key, source, None, title, "https://example.org/" + key, None, iso(ago), iso(ago), '["empresas"]', json.dumps(tickers), cluster, None))
        conn.commit()
        newspages._mem.clear()
        # only the rows above: research / international feed items another test left in bi_item stay out
        for name in ("ensure", "bi_rows"):
            p = mock.patch.object(newspages, name, return_value=[] if name == "bi_rows" else None)
            p.start()
            self.addCleanup(p.stop)
        self.addCleanup(newspages._mem.clear)

    def test_top_counts_items_and_filters(self):
        out = nr.h_top({"period": "8H"})
        lead = out["stories"][0]
        self.assertEqual((lead["outlets"], lead["items"], lead["size"]), (2, 3, 2.5))
        self.assertEqual(out["total"], 2)
        self.assertEqual(out["topics"][0]["id"], "empresas")
        self.assertEqual([s["title"] for s in nr.h_top({"q": "vale"})["stories"]], ["Vale revisa meta"])
        self.assertEqual(nr.h_top({"tickers": "PETR4"})["total"], 1)
        self.assertEqual(nr.h_top({"topic": "juros"})["total"], 0)
        self.assertEqual(nr.h_top({"hide": "InfoMoney"})["total"], 2)  # hiding goes by the outlet that leads
        self.assertEqual(nr.h_top({"hide": "Valor"})["total"], 0)
        self.assertEqual(nr.h_top({"lang": "en"})["total"], 0)
        self.assertEqual(nr.h_top({"sort": "time"})["stories"][0]["latest"][:13], iso(0.5)[:13])
        with self.assertRaises(ValueError):
            nr.h_top({"sort": "clicks"})

    def test_stocks_rank_gpmr(self):
        self.assertEqual(nr.h_stocks({})["groups"][0]["ticker"], "PETR4")
        rank = nr.h_rank({})
        self.assertTrue(rank["base_short"])  # the store is hours old: no full previous day to compare with
        self.assertEqual(rank["top"][0]["id"], "PETR4")
        with self.assertRaises(ValueError):
            nr.h_rank({"by": "outlet"})
        g = nr.h_gpmr({})
        self.assertEqual((g["ticker"], g["picked"]), ("PETR4", True))
        self.assertEqual(sum(d["n"] for d in g["days"].values()), 1)
        g = nr.h_gpmr({"ticker": "vale3"})
        self.assertEqual((g["ticker"], g["picked"], [s["title"] for s in g["stories"]]), ("VALE3", False, ["Vale revisa meta"]))


class Personal(unittest.TestCase):
    def setUp(self):
        for name in nr.CAPS:
            nr.clear(name)

    def test_reads_dedupe_and_order(self):
        a = {"key": "a", "title": "A", "url": "javascript:alert(1)", "publisher": "Valor", "tickers": ["PETR4"], "junk": "x"}
        first = nr.record_read(a, "2026-12-01T10:00:00Z")
        self.assertIsNone(first["url"])  # only http links are kept
        self.assertNotIn("junk", first)
        self.assertEqual(nr.record_read(a, "2026-12-01T10:05:00Z")["n"], 1)  # same reading
        self.assertEqual(nr.record_read(a, "2026-12-01T12:00:00Z")["n"], 2)
        nr.record_read({"key": "b", "title": "B"}, "2026-12-02T10:00:00Z")
        out = nr.h_reads({})
        self.assertEqual([x["key"] for x in out["reads"]], ["b", "a"])
        self.assertEqual([x["key"] for x in out["most"]], ["a", "b"])
        self.assertEqual(out["reads"][1]["first"], "2026-12-01T10:00:00Z")
        nr.delete_read("a")
        self.assertEqual([x["key"] for x in nr.h_reads({})["reads"]], ["b"])
        nr.clear("reads")
        self.assertEqual(nr.h_reads({})["reads"], [])

    def test_reads_cap_and_bad_input(self):
        with mock.patch.dict(nr.CAPS, {"reads": 3}):
            for i in range(5):
                nr.record_read({"key": f"k{i}", "title": "t"})
            self.assertEqual([x["key"] for x in nr.h_reads({})["reads"]].__len__(), 3)
        for bad in (None, {}, {"key": "k"}, "text"):
            with self.assertRaises(ValueError):
                nr.record_read(bad)
        store.kv_set(nr.KV["reads"], "not json")
        self.assertEqual(nr.h_reads({})["reads"], [])

    def test_later(self):
        s = {"key": "a", "title": "A"}
        nr.set_later(s, True)
        nr.set_later(s, True)
        self.assertEqual(len(nr.h_reads({})["later"]), 1)
        nr.set_later(s, False)
        self.assertEqual(nr.h_reads({})["later"], [])

    def test_searches(self):
        nr.record_search("nse", "petrobras   F:NEWS")
        nr.record_search("nse", "PETROBRAS F:news")  # the same search again, at once
        nr.record_search("tni", "vale")
        out = nr.h_searches({})["searches"]
        self.assertEqual([(x["kind"], x["n"]) for x in out], [("tni", 1), ("nse", 1)])
        nr.delete_search("nse", "petrobras f:news")
        self.assertEqual([x["kind"] for x in nr.h_searches({})["searches"]], ["tni"])
        for kind, words in (("web", "a"), ("nse", "  ")):
            with self.assertRaises(ValueError):
                nr.record_search(kind, words)
        nr.clear("searches")
        self.assertEqual(nr.h_searches({})["searches"], [])


class Fixtures(unittest.TestCase):
    def test_answers_without_network_or_store(self):
        with mock.patch.object(config, "MODE", "fixtures"), mock.patch.object(newspages, "ensure", side_effect=AssertionError("network")), \
                mock.patch.object(newspages, "stories", side_effect=AssertionError("store")):
            top = nr.h_top({"period": "1w"})
            self.assertTrue(top["fixtures"])
            self.assertEqual(top["total"], len(nr._FIXTURES))
            self.assertTrue(all(s["title"].startswith(("Exemplo", "Example")) for s in top["stories"]))
            self.assertEqual(nr.h_stocks({})["groups"][0]["ticker"], "PETR4")
            self.assertFalse(nr.h_rank({})["base_short"])
            self.assertEqual(nr.h_gpmr({})["ticker"], "PETR4")


if __name__ == "__main__":
    unittest.main()
